"""`grep` finds files in every repo, `get` opens one."""

import asyncio
import difflib
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from itertools import islice, zip_longest
from pathlib import PurePosixPath
from typing import Any

import yaml

from .git import Entry, Match, Snapshot

SNIPPETS_PER_FILE = 3
MAX_LINE = 300
_HIDDEN = ".obsidian"
_FRONTMATTER = re.compile(r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


class FilesError(Exception):
    """The request cannot be answered; the message is meant for the user."""


Repos = dict[str, Snapshot]  # by user/repo id


async def grep(
    repos: Repos,
    pattern: str,
    *,
    regex: bool = False,
    case_sensitive: bool = False,
    path: str | None = None,
    context: int = 0,
    max_files: int = 20,
) -> dict[str, Any]:
    """Search every repo."""
    if not pattern.strip() or "\n" in pattern or "\0" in pattern:
        raise FilesError("pattern must be one non-empty line of text")
    path = path.strip().removeprefix("./").strip("/") if path else ""
    pathspecs = [f":(top){path}"] if path else []
    if path.split("/")[0] != _HIDDEN:
        pathspecs.append(f":(top,exclude){_HIDDEN}")

    results = await asyncio.gather(
        *(
            repo.grep(pattern, regex=regex, case_sensitive=case_sensitive, pathspecs=pathspecs)
            for repo in repos.values()
        )
    )
    found: dict[str, dict[str, list[Match]]] = {}
    for repo, matches in zip(repos, results, strict=True):
        by_path = defaultdict(list)
        for match in matches:
            by_path[match.path].append(match)
        found[repo] = by_path

    chosen = _choose(found, max_files)
    described = await asyncio.gather(
        *(
            _describe_all(repo, repos[repo], {p: found[repo][p] for p in paths}, context)
            for repo, paths in chosen.items()
        )
    )
    files = [file for group in described for file in group]
    total = sum(map(len, found.values()))
    return {
        "total_files": total,
        "files_by_repo": {repo: len(by_path) for repo, by_path in found.items()},
        "truncated": total > len(files),
        "files": sorted(files, key=lambda f: -f["match_count"]),
    }


def _choose(found: dict[str, dict[str, list[Match]]], limit: int) -> dict[str, list[str]]:
    """Pick the best files of each repo in turn, so a big repo cannot crowd out a small one."""
    ranked = (
        [(repo, path) for path in sorted(by_path, key=lambda p: (-len(by_path[p]), p))]
        for repo, by_path in found.items()
    )
    turns = (pick for turn in zip_longest(*ranked) for pick in turn if pick)
    chosen: dict[str, list[str]] = defaultdict(list)
    for repo, path in islice(turns, limit):
        chosen[repo].append(path)
    return chosen


async def _describe_all(
    repo: str, snapshot: Snapshot, matches: dict[str, list[Match]], context: int
) -> list[dict[str, Any]]:
    entries = [entry for entry in await snapshot.files() if entry.path in matches]
    contents = await snapshot.read(entries)
    return [
        {"repo": repo} | _describe(entry, content, matches[entry.path], context)
        for entry, content in zip(entries, contents, strict=True)
    ]


def _describe(entry: Entry, content: bytes, matches: list[Match], context: int) -> dict[str, Any]:
    result: dict[str, Any] = {"path": entry.path, "name": PurePosixPath(entry.path).stem}
    if frontmatter := _frontmatter(content):
        result["frontmatter"] = frontmatter
    result |= {
        "size_bytes": entry.size,
        "match_count": len(matches),
        "snippets": _snippets(content, matches, context),
    }
    return result


def _frontmatter(content: bytes) -> dict[str, Any] | None:
    found = _FRONTMATTER.match(content.decode("utf-8", "replace"))
    if not found:
        return None
    try:
        data = yaml.safe_load(found[1])
        # YAML has dates and other values that JSON lacks.
        return json.loads(json.dumps(data, default=str)) if isinstance(data, dict) else None
    except (yaml.YAMLError, TypeError, ValueError, RecursionError):
        return None


def _snippets(content: bytes, matches: list[Match], context: int) -> list[dict[str, Any]]:
    lines = content.split(b"\n")
    snippets: list[dict[str, Any]] = []
    shown = 0  # last line already covered by a snippet
    for match in matches:
        if match.line <= shown:
            continue
        if len(snippets) == SNIPPETS_PER_FILE:
            break
        first = max(match.line - context, shown + 1, 1)
        shown = min(match.line + context, len(lines))
        text = [
            _cut(lines[number - 1], match.column if number == match.line else 0)
            for number in range(first, shown + 1)
        ]
        snippets.append({"line": match.line, "text": "\n".join(text)})
    return snippets


def _cut(line: bytes, column: int) -> str:
    """Shorten a long line around the match: in Obsidian a paragraph is one line."""
    text = line.decode("utf-8", "replace").rstrip("\r")
    if len(text) <= MAX_LINE:
        return text
    position = len(line[:column].decode("utf-8", "replace"))
    start = max(0, min(position - MAX_LINE // 3, len(text) - MAX_LINE))
    end = start + MAX_LINE
    return f"{'…' if start else ''}{text[start:end]}{'…' if end < len(text) else ''}"


async def get(
    repos: Repos, name: str, *, offset: int | None = None, limit: int | None = None
) -> str:
    listings = await asyncio.gather(*(repo.files() for repo in repos.values()))
    repo, entry = _resolve(
        name,
        [(repo, e) for repo, files in zip(repos, listings, strict=True) for e in files],
    )
    [content] = await repos[repo].read([entry])
    if b"\0" in content[:8000]:
        raise FilesError(f"{entry.path} is a binary file ({entry.size} bytes), not text")
    text = content.decode("utf-8", "replace")
    if offset is None and limit is None:
        return text
    start = (offset or 1) - 1
    lines = text.split("\n")
    return "\n".join(lines[start : None if limit is None else start + limit])


def _resolve(name: str, files: list[tuple[str, Entry]]) -> tuple[str, Entry]:
    wanted = name.strip().removeprefix("./").strip("/")
    if not wanted:
        raise FilesError("name must not be empty")
    visible = [(repo, e) for repo, e in files if e.path.split("/")[0] != _HIDDEN]

    def named(normalize: Callable[[str], str]) -> list[tuple[str, Entry]]:
        targets = tuple(f"/{normalize(target)}" for target in (wanted, f"{wanted}.md"))
        return [(repo, e) for repo, e in visible if f"/{normalize(e.path)}".endswith(targets)]

    attempts = (
        lambda: [(repo, e) for repo, e in files if e.path == name],
        lambda: [(repo, e) for repo, e in files if e.path in (wanted, f"{wanted}.md")],
        lambda: named(_nfc),
        lambda: named(_fold),
    )
    for attempt in attempts:
        found = attempt()
        if len(found) == 1:
            return found[0]
        if found:
            raise FilesError(
                f"{len(found)} files match {name!r}. Call get again with one of these:"
                + _options(found)
            )

    stems = defaultdict(list)
    for repo, entry in visible:
        stems[_fold(PurePosixPath(entry.path).stem)].append((repo, entry))
    close = difflib.get_close_matches(_fold(PurePosixPath(wanted).stem), stems, n=5)
    similar = _options([file for stem in close for file in stems[stem]])
    raise FilesError(
        f"No file named {name!r}." + (f" Similar names:{similar}" if similar else " Try grep.")
    )


def _options(files: list[tuple[str, Entry]]) -> str:
    return "".join(f"\n- repo={repo!r} name={entry.path!r}" for repo, entry in files)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _fold(text: str) -> str:
    """Ignore case and accents."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))
