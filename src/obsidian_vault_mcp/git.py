"""Git as a file transport: fetch the latest `main` of a remote and read files from it.

Everything goes through the machine's own `git`, so SSH keys, credential helpers and
`~/.gitconfig` apply as they do in a terminal. Nothing here authenticates by itself.
"""

import asyncio
import contextlib
import fcntl
import hashlib
import os
import re
import signal
from dataclasses import dataclass
from pathlib import Path

BRANCH = "refs/heads/main"
FIRST_FETCH_TIMEOUT = 600
FETCH_TIMEOUT = 60
READ_TIMEOUT = 30

# Set by git when it runs hooks. Inherited, they would point us at another repository.
_REPO_ENV = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
}


class GitError(Exception):
    """A git command failed; the message is meant for the user."""


def cache_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return Path(base).expanduser() / "obsidian-vault-mcp"


def _git_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _REPO_ENV}
    return env | {
        "GIT_TERMINAL_PROMPT": "0",
        # Leaves out ext::, which runs arbitrary commands.
        "GIT_ALLOW_PROTOCOL": "ssh:https:http:git:file",
        # UTF-8 makes `grep -i` match É with é; C keeps the messages we match in English.
        "LC_ALL": "C.UTF-8",
        "LANGUAGE": "",
    }


async def _run(
    *args: str, timeout: float, stdin: bytes | None = None, ok: tuple[int, ...] = (0,)
) -> bytes:
    try:
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            stdin=asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_git_env(),
            # No controlling terminal: ssh fails instead of waiting for a password there.
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise GitError("git is not installed or not on PATH") from exc
    try:
        async with asyncio.timeout(timeout):
            stdout, stderr = await process.communicate(stdin)
    except TimeoutError as exc:
        raise GitError(f"git did not finish within {timeout:g}s") from exc
    finally:
        if process.returncode is None:
            # The whole group, so ssh goes too.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    if process.returncode not in ok:
        raise GitError(_redact(stderr.decode("utf-8", "replace").strip()) or "git failed")
    return stdout


def _redact(text: str) -> str:
    """Drop credentials embedded in URLs."""
    return re.sub(r"(\w+://)[^/@\s]+@", r"\1", text)


@dataclass(frozen=True)
class Entry:
    """A regular file in the tree."""

    path: str
    blob: str
    size: int


@dataclass(frozen=True)
class Match:
    path: str
    line: int  # 1-based
    column: int  # 0-based byte offset of the first match in the line


@dataclass(frozen=True)
class Snapshot:
    """One state of `main`, so that everything a call reads is consistent."""

    git_dir: Path
    commit: str

    async def _git(self, *args: str, **kwargs) -> bytes:
        return await _run(f"--git-dir={self.git_dir}", *args, timeout=READ_TIMEOUT, **kwargs)

    async def files(self) -> list[Entry]:
        output = await self._git("ls-tree", "-r", "-z", "-l", "--full-tree", self.commit)
        entries = []
        for record in output.decode("utf-8", "surrogateescape").split("\0"):
            if not record:
                continue
            meta, path = record.split("\t", 1)
            mode, _, blob, size = meta.split()
            if mode.startswith("100"):  # skips symlinks and submodules
                entries.append(Entry(path, blob, int(size)))
        return entries

    async def read(self, entries: list[Entry]) -> list[bytes]:
        if not entries:
            return []
        request = "".join(f"{entry.blob}\n" for entry in entries).encode()
        output = await self._git("cat-file", "--batch", stdin=request)
        contents, position = [], 0
        for entry in entries:
            # "<sha> blob <size>\n<bytes>\n"
            start = output.index(b"\n", position) + 1
            contents.append(output[start : start + entry.size])
            position = start + entry.size + 1
        return contents

    async def grep(
        self, pattern: str, *, regex: bool, case_sensitive: bool, pathspecs: list[str]
    ) -> list[Match]:
        # The explicit --no-* flags keep the user's git config from changing the format.
        output = await self._git(
            "grep",
            *("-I", "-z", "-n", "--column", "--full-name"),
            *("--no-color", "--no-heading", "--no-break"),
            "-E" if regex else "-F",
            *(() if case_sensitive else ("-i",)),
            *("-e", pattern, self.commit, "--", *pathspecs),
            ok=(0, 1),  # 1 means no matches
        )
        matches = []
        prefix = len(self.commit) + 1
        for record in output.split(b"\n"):
            parts = record.split(b"\0", 3)
            if len(parts) == 4:
                path = parts[0].decode("utf-8", "surrogateescape")[prefix:]
                matches.append(Match(path, int(parts[1]), int(parts[2]) - 1))
        return matches


class Remotes:
    """Fetches remotes, sharing one fetch between concurrent calls for the same URL."""

    def __init__(self) -> None:
        self._running: dict[str, asyncio.Task[Snapshot]] = {}

    async def latest(self, url: str) -> Snapshot:
        """Fetch `main` and return it. Raises instead of falling back to older content."""
        task = self._running.get(url)
        if task is None:
            task = asyncio.create_task(_fetch(url))
            self._running[url] = task
            task.add_done_callback(lambda _: self._running.pop(url, None))
        # A cancelled call must not abort the fetch others are waiting for.
        return await asyncio.shield(task)


async def _fetch(url: str) -> Snapshot:
    git_dir = cache_root() / f"{hashlib.sha256(url.encode()).hexdigest()[:16]}.git"
    cache_root().mkdir(parents=True, exist_ok=True, mode=0o700)
    first = not (git_dir / "shallow").exists()
    timeout = FIRST_FETCH_TIMEOUT if first else FETCH_TIMEOUT
    try:
        async with _lock(git_dir.with_suffix(".lock"), timeout):
            if not (git_dir / "HEAD").exists():
                await _run(
                    "init", "-q", "--bare", "--initial-branch=main", str(git_dir), timeout=30
                )
            await _run(
                f"--git-dir={git_dir}",
                *("fetch", "-q", "--depth=1", "--no-tags", "--no-recurse-submodules"),
                *("--no-write-fetch-head", "--", url, f"+{BRANCH}:{BRANCH}"),
                timeout=timeout,
            )
            commit = await _run(
                f"--git-dir={git_dir}", "rev-parse", "--verify", BRANCH, timeout=READ_TIMEOUT
            )
    except GitError as exc:
        if "couldn't find remote ref" in str(exc):
            raise GitError(f"{_redact(url)} has no main branch") from exc
        raise GitError(f"Could not fetch main from {_redact(url)}: {exc}") from exc
    return Snapshot(git_dir, commit.decode().strip())


@contextlib.asynccontextmanager
async def _lock(path: Path, timeout: float):
    """Exclude other server processes: each MCP client starts its own."""
    with open(path, "w") as file:
        try:
            async with asyncio.timeout(timeout):
                while True:
                    try:
                        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        await asyncio.sleep(0.05)
        except TimeoutError as exc:
            raise GitError("another process is still fetching this repository") from exc
        yield
