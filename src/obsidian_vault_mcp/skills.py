"""Skills from git remotes, served by FastMCP's Skills extension.

See https://gofastmcp.com/docs/servers/skills#dynamic-skills
"""

import asyncio
from pathlib import PurePosixPath

from fastmcp import Skill
from fastmcp.skills.provider import SkillCatalogProvider
from fastmcp.utilities.logging import get_logger

from .config import SkillSource, load_config
from .git import Entry, GitError, Remotes, Snapshot

logger = get_logger(__name__)

ENTRY_FILE = "SKILL.md"
# FastMCP's own limits, checked before loading the files into memory.
MAX_FILES = 512
MAX_BYTES = 16 * 1024 * 1024


class GitSkills(SkillCatalogProvider):
    """Every skill in the configured repos, at `skill://<source>/<skill>/`.

    FastMCP calls `load_skills()` once per MCP request, so each request sees the
    current `main`. Skills are built in memory and never written to disk.
    """

    def __init__(self, remotes: Remotes) -> None:
        super().__init__()
        self._remotes = remotes

    async def load_skills(self) -> dict[str, Skill]:
        sources = load_config().skills
        results = await asyncio.gather(
            *(self._load(source) for source in sources), return_exceptions=True
        )
        catalog: dict[str, Skill] = {}
        failures: list[GitError] = []
        for source, result in zip(sources, results, strict=True):
            if isinstance(result, GitError):
                logger.error("Skipping skill source %s: %s", source.name, result)
                failures.append(result)
            elif isinstance(result, BaseException):
                raise result
            else:
                catalog |= result
        if failures and len(failures) == len(sources):
            raise GitError("; ".join(map(str, failures)))
        return catalog

    async def _load(self, source: SkillSource) -> dict[str, Skill]:
        repo = await self._remotes.latest(source.url)
        skills: dict[str, Skill] = {}
        for folder, entries in _skill_folders(await repo.files()).items():
            try:
                skill = await _build(repo, folder, entries)
            except ValueError as exc:
                logger.warning("Skipping skill %s in %s: %s", folder or "/", source.name, exc)
                continue
            path = f"{source.name}/{skill.name}"
            if path in skills:
                logger.warning("Skipping %s in %s: duplicate name", folder, source.name)
                continue
            skills[path] = skill
        return skills


def _skill_folders(entries: list[Entry]) -> dict[str, list[Entry]]:
    """Group files by skill folder. A SKILL.md inside another skill is one of its files."""
    folders: dict[str, list[Entry]] = {}
    found = (
        str(PurePosixPath(entry.path).parent)
        for entry in entries
        if PurePosixPath(entry.path).name == ENTRY_FILE
    )
    for folder in sorted(found, key=lambda f: (0 if f == "." else f.count("/") + 1, f)):
        if folder == ".":  # the repo itself is a skill
            return {"": entries}
        if not any(folder.startswith(f"{outer}/") for outer in folders):
            folders[folder] = [e for e in entries if e.path.startswith(f"{folder}/")]
    return folders


async def _build(repo: Snapshot, folder: str, entries: list[Entry]) -> Skill:
    if len(entries) > MAX_FILES:
        raise ValueError(f"more than {MAX_FILES} files")
    if sum(entry.size for entry in entries) > MAX_BYTES:
        raise ValueError(f"larger than {MAX_BYTES} bytes")
    prefix = len(folder) + 1 if folder else 0
    contents = await repo.read(entries)
    skill = Skill.from_files(
        {entry.path[prefix:]: data for entry, data in zip(entries, contents, strict=True)}
    )
    if folder and skill.name != PurePosixPath(folder).name:
        raise ValueError(f"folder name must match the skill name {skill.name!r}")
    return skill
