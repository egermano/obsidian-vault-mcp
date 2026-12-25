# obsidian-vault-mcp

Search and read your Obsidian vault from any AI coding session, straight from git.

`obsidian-vault-mcp` is a local [MCP](https://modelcontextprotocol.io) server, written in Python with [FastMCP](https://gofastmcp.com). Point it at the git repository that holds your vault, and at any repositories with agent skills, and your assistant can look things up in all of them.

It uses the `git` already on your machine, with the credentials you already have. There is no API token to create, and it works with GitHub, GitLab, a self-hosted server or any other git host.

## Why I built this

I have used Obsidian for many years. It has become my second brain and the place where I keep what I know. I wanted that knowledge at hand whenever I needed it in my opencode and Claude sessions, so I built an MCP server to reach it.

## For teams

This is also very useful for companies that want every employee to share a single knowledge base. Keep the documentation in one git repository, have each person run the server on their own machine, and every assistant answers from the same source.

- Everyone reads the latest `main`, so an update reaches the whole team as soon as it is merged.
- Your git host already decides who can read each repository. The server uses each person's own git access and adds no permissions of its own.
- Shared skills, playbooks and templates can live in their own repositories, next to the knowledge base.

The files do not have to come from Obsidian: any git repository with text files works.

## Tools

| Tool | What it does |
|---|---|
| `grep` | Finds the files that mention a term, always across every configured repository. Returns the repo, path, frontmatter, size, match count and short snippets. |
| `get` | Opens a whole file, from the `path` and `repo` that `grep` returned or just from its name. If the name exists in several places, it lists them. |
| `list_resources`, `read_resource` | Give access to the skills in clients that only support tools. |

Skills follow the [FastMCP Skills extension](https://gofastmcp.com/docs/servers/skills) and are published at `skill://<source>/<skill>/SKILL.md`. They are read from their own repositories on each request and never copied into this one.

## Install

You need Linux or macOS, git 2.29 or later, and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
uv tool install git+https://github.com/egermano/obsidian-vault-mcp
```

To update later, run `uv tool upgrade obsidian-vault-mcp`.

## Configure

Create `~/.config/obsidian-vault-mcp/config.json`:

```json
{
  "vault": { "url": "git@github.com:you/your-vault.git" },
  "skills": [
    { "name": "skills", "url": "git@github.com:you/skills.git" }
  ]
}
```

- `vault` is the main repository.
- `skills` is optional. Any `SKILL.md` found in these repositories is published as a skill, and `grep` and `get` cover all of their files. A repository with no skills works here too.

The file is read again on every call, so you can add a repository without restarting anything. Set `OBSIDIAN_VAULT_MCP_CONFIG` to use a different path.

If `git ls-remote <url>` works in your terminal without asking for anything, the server can read that repository.

## Add it to your client

Desktop apps often do not see your shell's `PATH`, so use the full path to the command. This prints it:

```bash
which obsidian-vault-mcp
```

**Claude Code**

```bash
claude mcp add --scope user obsidian-vault-mcp -- "$(which obsidian-vault-mcp)"
```

**Claude Desktop**, in `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "obsidian-vault-mcp": { "command": "/full/path/to/obsidian-vault-mcp" }
  }
}
```

**opencode**, in `~/.config/opencode/opencode.json`:

```json
{
  "mcp": {
    "obsidian-vault-mcp": {
      "type": "local",
      "command": ["/full/path/to/obsidian-vault-mcp"],
      "enabled": true
    }
  }
}
```

**Codex**, in `~/.codex/config.toml`:

```toml
[mcp_servers.obsidian-vault-mcp]
command = "/full/path/to/obsidian-vault-mcp"
tool_timeout_sec = 120
```

The first call downloads your repositories and can take a while with a large vault. If a desktop app cannot authenticate over SSH and your key depends on ssh-agent, pass `SSH_AUTH_SOCK` in that client's environment settings for the server.

## Before you use it

- **Your notes are sent to your AI provider.** The server runs locally and only reads, but whatever `grep` and `get` return goes to the model your client uses. Do not add repositories whose content must not leave your machine or company.
- **Only add repositories you trust.** Skills are instructions that your agent may follow, and notes can contain instructions too. Anyone who can push to a configured repository can influence your sessions.
- **A local copy is kept.** Git has to download files to read them. Its data stays in `~/.cache/obsidian-vault-mcp`, so protect it as you would the vault itself. You can delete it at any time.

## How it works

Git is only a way to transport files here. Every call fetches the latest `main` and reads from it. There is no history, branch or version to choose.

- Only what has been pushed to `main` is visible. Local edits appear after you push them.
- Each call waits for the network, typically a few seconds.
- If a repository cannot be fetched, you get an error instead of old content. When only some fail, `grep` searches the rest and lists the others under `unavailable_repos`.
- A skill includes only the files in its own folder. Reach the rest of its repository with `grep` and `get`.
- Invalid skills, such as one whose name differs from its folder, are skipped with a warning in the log.
- Windows is not supported.

## Development

```bash
git clone https://github.com/egermano/obsidian-vault-mcp
cd obsidian-vault-mcp
uv sync
uv run pytest
uv run ruff check .
```

## License

[MIT](LICENSE)
