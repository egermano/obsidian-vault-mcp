"""The MCP server, over stdio."""

from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.transforms import ResourcesAsTools
from pydantic import Field

from . import vault
from .config import ConfigError, load_config
from .git import GitError, Remotes, Snapshot
from .skills import GitSkills

INSTRUCTIONS = """\
Read-only access to the user's personal Obsidian vault and to their agent skills.

Vault: call `grep` to find notes that mention a term. It returns metadata and short
snippets only. Choose from those, then call `get` with a result's `path` to read the
whole note. If you already know the note's name, call `get` directly.

Skills: they are resources at skill://<source>/<skill>/SKILL.md. If you cannot list or
read resources, call `list_resources` to see each skill's description and
`read_resource` to open it. Relative paths in a SKILL.md are resources next to it.
"""

READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}


def create_server() -> FastMCP:
    remotes = Remotes()
    mcp = FastMCP("personal-vault", instructions=INSTRUCTIONS, providers=[GitSkills(remotes)])

    async def latest_vault() -> Snapshot:
        return await remotes.latest(load_config().vault.url)

    @mcp.tool(annotations=READ_ONLY)
    async def grep(
        pattern: Annotated[str, Field(description="Text to look for.")],
        regex: Annotated[
            bool, Field(description="Treat pattern as a POSIX extended regex (no \\d).")
        ] = False,
        case_sensitive: bool = False,
        path: Annotated[
            str | None,
            Field(description="Limit to a folder, file or glob, e.g. 'Projetos/OBG' or '*.csv'."),
        ] = None,
        context: Annotated[
            int, Field(ge=0, le=10, description="Lines to show around each match.")
        ] = 0,
        max_files: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> dict[str, Any]:
        """Find the vault files that mention a term.

        Returns each file's path, frontmatter, size, match count and a few snippets,
        never the whole file. Pass a result's `path` to `get` to read it in full.
        """
        try:
            return await vault.grep(
                await latest_vault(),
                pattern,
                regex=regex,
                case_sensitive=case_sensitive,
                path=path,
                context=context,
                max_files=max_files,
            )
        except (ConfigError, GitError, vault.VaultError) as exc:
            raise ToolError(str(exc)) from exc

    # Without an output schema the note is sent once, as plain text.
    @mcp.tool(annotations=READ_ONLY, output_schema=None)
    async def get(
        name: Annotated[
            str, Field(description="A `path` returned by grep, or a file name with or without .md.")
        ],
        offset: Annotated[
            int | None, Field(ge=1, description="First line, from 1. Omit to read the whole file.")
        ] = None,
        limit: Annotated[int | None, Field(ge=1, description="Number of lines.")] = None,
    ) -> str:
        """Read a whole vault file.

        If several files share the name, the error lists their paths to choose from.
        """
        try:
            return await vault.get(await latest_vault(), name, offset=offset, limit=limit)
        except (ConfigError, GitError, vault.VaultError) as exc:
            raise ToolError(str(exc)) from exc

    mcp.add_transform(ResourcesAsTools(mcp))
    return mcp


def main() -> None:
    create_server().run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
