"""`grep` finds notes, `get` opens them."""

import difflib
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any

import yaml

from .git import Entry, Match, Snapshot

SNIPPETS_PER_FILE = 3
MAX_LINE = 300
_HIDDEN = ".obsidian"
_FRONTMATTER = re.compile(r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


class VaultError(Exception):
    """The request cannot be answered; the message is meant for the user."""


async def grep(
    vault: Snapshot,
    pattern: str,
    *,
    regex: bool = False,
    case_sensitive: bool = False,
    path: str | None = None,
    context: int = 0,
    max_files: int = 20,
) -> dict[str, Any]:
    if not pattern.strip() or "\n" in pattern or "\0" in pattern:
        raise VaultError("pattern must be one non-empty line of text")
    path = path.strip().removeprefix("./").strip("/") if path else ""
    pathspecs = [f":(top){path}"] if path else []
    if path.split("/")[0] != _HIDDEN:
        pathspecs.append(f":(top,exclude){_HIDDEN}")

    matches: dict[str, list[Match]] = defaultdict(list)
    for match in await vault.grep(
        pattern, regex=regex, case_sensitive=case_sensitive, pathspecs=pathspecs
    ):
        matches[match.path].append(match)

    ranked = sorted(matches, key=lambda p: (-len(matches[p]), p))[:max_files]
    entries = {entry.path: entry for entry in await vault.files()} if ranked else {}
    contents = await vault.read([entries[p] for p in ranked])
    return {
        "total_files": len(matches),
        "truncated": len(matches) > len(ranked),
        "files": [
            _describe(entries[p], content, matches[p], context)
            for p, content in zip(ranked, contents, strict=True)
        ],
    }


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
    vault: Snapshot, name: str, *, offset: int | None = None, limit: int | None = None
) -> str:
    entry = _resolve(name, await vault.files())
    [content] = await vault.read([entry])
    if b"\0" in content[:8000]:
        raise VaultError(f"{entry.path} is a binary file ({entry.size} bytes), not text")
    text = content.decode("utf-8", "replace")
    if offset is None and limit is None:
        return text
    start = (offset or 1) - 1
    lines = text.split("\n")
    return "\n".join(lines[start : None if limit is None else start + limit])


def _resolve(name: str, entries: list[Entry]) -> Entry:
    by_path = {entry.path: entry for entry in entries}
    if name in by_path:
        return by_path[name]
    wanted = name.strip().removeprefix("./").strip("/")
    if not wanted:
        raise VaultError("name must not be empty")
    for path in (wanted, f"{wanted}.md"):
        if path in by_path:
            return by_path[path]

    visible = [entry for entry in entries if entry.path.split("/")[0] != _HIDDEN]
    for normalize in (_nfc, _fold):
        targets = {normalize(wanted), normalize(f"{wanted}.md")}
        found = [
            entry
            for entry in visible
            if any(f"/{normalize(entry.path)}".endswith(f"/{target}") for target in targets)
        ]
        if len(found) == 1:
            return found[0]
        if found:
            options = "\n".join(f"- {entry.path}" for entry in found)
            raise VaultError(
                f"{len(found)} files match {name!r}. Call get again with one of these paths:\n"
                f"{options}"
            )

    stems = defaultdict(list)
    for entry in visible:
        stems[_fold(PurePosixPath(entry.path).stem)].append(entry.path)
    close = difflib.get_close_matches(_fold(PurePosixPath(wanted).stem), stems, n=5)
    hint = "".join(f"\n- {path}" for stem in close for path in stems[stem])
    raise VaultError(
        f"No file named {name!r}." + (f" Similar names:{hint}" if hint else " Try grep.")
    )


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _fold(text: str) -> str:
    """Ignore case and accents."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))
