"""The MCP server, over stdio."""

import asyncio
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.transforms import ResourcesAsTools
from pydantic import Field

from . import files
from .config import ConfigError, load_config
from .git import GitError, Remotes
from .skills import GitSkills

INSTRUCTIONS = """\
Read-only access to the user's Obsidian vault and to the repos with their agent
skills, playbooks and templates.

Files: call `grep` to find files that mention a term. It always searches the vault and
every other configured repo, and returns metadata and short snippets only. Choose from
those, then call `get` with a result's `path` and `repo` to read the whole file. If you
already know the file's name, call `get` directly.

Skills: they are resources at skill://<source>/<skill>/SKILL.md. If you cannot list or
read resources, call `list_resources` to see each skill's description and
`read_resource` to open it. Relative paths in a SKILL.md are resources next to it.
"""

READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}


def create_server() -> FastMCP:
    remotes = Remotes()
    mcp = FastMCP("obsidian-vault-mcp", instructions=INSTRUCTIONS, providers=[GitSkills(remotes)])

    async def latest(wanted: dict[str, str]) -> tuple[files.Repos, dict[str, str]]:
        """Fetch the repos. Returns those that answered and the error of each that did not."""
        results = await asyncio.gather(
            *(remotes.latest(url) for url in wanted.values()), return_exceptions=True
        )
        repos, errors = {}, {}
        for repo, result in zip(wanted, results, strict=True):
            if isinstance(result, GitError):
                errors[repo] = str(result)
            elif isinstance(result, BaseException):
                raise result
            else:
                repos[repo] = result
        if not repos:
            raise GitError("; ".join(errors.values()))
        return repos, errors

    @mcp.tool(annotations=READ_ONLY)
    async def grep(
        pattern: Annotated[str, Field(description="Text to look for.")],
        regex: Annotated[
            bool, Field(description="Treat pattern as a POSIX extended regex (no \\d).")
        ] = False,
        case_sensitive: bool = False,
        path: Annotated[
            str | None,
            Field(
                description="Limit to a folder, file or glob, e.g. 'Projects/Website' or '*.csv'."
            ),
        ] = None,
        context: Annotated[
            int, Field(ge=0, le=10, description="Lines to show around each match.")
        ] = 0,
        max_files: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> dict[str, Any]:
        """Find the files that mention a term, in the vault and every other repo.

        Returns each file's repo, path, frontmatter, size, match count and a few snippets,
        never the whole file. Pass a result's `path` and `repo` to `get` to read it in full.
        """
        try:
            repos, errors = await latest(load_config().repos())
            result = await files.grep(
                repos,
                pattern,
                regex=regex,
                case_sensitive=case_sensitive,
                path=path,
                context=context,
                max_files=max_files,
            )
            return result | ({"unavailable_repos": errors} if errors else {})
        except (ConfigError, GitError, files.FilesError) as exc:
            raise ToolError(str(exc)) from exc

    # Without an output schema the note is sent once, as plain text.
    @mcp.tool(annotations=READ_ONLY, output_schema=None)
    async def get(
        name: Annotated[
            str, Field(description="A `path` returned by grep, or a file name with or without .md.")
        ],
        repo: Annotated[
            str | None,
            Field(description="The `repo` returned by grep, as user/repo. Omit to look in all."),
        ] = None,
        offset: Annotated[
            int | None, Field(ge=1, description="First line, from 1. Omit to read the whole file.")
        ] = None,
        limit: Annotated[int | None, Field(ge=1, description="Number of lines.")] = None,
    ) -> str:
        """Read a whole file from the vault or another repo.

        If several files share the name, the error lists each repo and path to choose from.
        """
        try:
            wanted = load_config().repos()
            if repo is not None:
                if repo not in wanted:
                    raise files.FilesError(
                        f"Unknown repo {repo!r}. Use one of: {', '.join(wanted)}"
                    )
                wanted = {repo: wanted[repo]}
            repos, errors = await latest(wanted)
            try:
                return await files.get(repos, name, offset=offset, limit=limit)
            except files.FilesError as exc:
                missing = f"\nCould not search: {'; '.join(errors.values())}" if errors else ""
                raise files.FilesError(f"{exc}{missing}") from exc
        except (ConfigError, GitError, files.FilesError) as exc:
            raise ToolError(str(exc)) from exc

    mcp.add_transform(ResourcesAsTools(mcp))
    return mcp


def main() -> None:
    create_server().run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
