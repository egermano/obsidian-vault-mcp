import json
import os
import subprocess
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.skills import SkillsClientExtension

from personal_vault_mcp.server import create_server


class Remote:
    """A local git repository standing in for a remote."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", self.path, *args], check=True, capture_output=True)

    def commit(self, files: dict[str, str | bytes]) -> "Remote":
        for name, content in files.items():
            file = self.path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content.encode() if isinstance(content, str) else content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        return self


def skill(name: str, description: str = "Does things.") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\nBody of {name}.\n"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for key in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(key)
    gitconfig = tmp_path / "gitconfig"
    # Settings that would change git grep's output if we let them.
    gitconfig.write_text(
        "[user]\nname = t\nemail = t@example.com\n"
        "[grep]\nlineNumber = false\nheading = true\nbreak = true\n[color]\nui = always\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("PERSONAL_VAULT_MCP_CONFIG", str(tmp_path / "config.json"))


@pytest.fixture
def remote(tmp_path):
    return lambda name: Remote(tmp_path / name)


@pytest.fixture
def configure(tmp_path):
    def write(vault: Remote | str, **skills: Remote | str) -> None:
        def url(remote):
            return remote if isinstance(remote, str) else f"file://{remote.path}"

        config = {
            "vault": {"url": url(vault)},
            "skills": [{"name": name, "url": url(repo)} for name, repo in skills.items()],
        }
        (tmp_path / "config.json").write_text(json.dumps(config))

    return write


@pytest.fixture
async def client():
    async with Client(create_server(), extensions=[SkillsClientExtension()]) as client:
        yield client
