"""User configuration. It lives outside the repo and is read again on every call."""

import os
import re
from pathlib import Path
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

ENV_VAR = "OBSIDIAN_VAULT_MCP_CONFIG"


class ConfigError(Exception):
    """The configuration file is missing or invalid."""


def _check_url(url: str) -> str:
    if url.startswith("-"):
        raise ValueError("a git URL cannot start with '-'")
    return os.path.expanduser(url)


GitUrl = Annotated[str, Field(min_length=1), AfterValidator(_check_url)]


class Vault(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: GitUrl


class SkillSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The name is the first segment of the skill:// URIs.
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
    url: GitUrl


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vault: Vault
    skills: list[SkillSource] = []

    @field_validator("skills")
    @classmethod
    def _unique_names(cls, sources: list[SkillSource]) -> list[SkillSource]:
        names = [source.name for source in sources]
        if len(names) != len(set(names)):
            raise ValueError("each skill source needs a unique name")
        return sources

    @model_validator(mode="after")
    def _distinct_repos(self) -> "Config":
        self.repos()
        return self

    def repos(self) -> dict[str, str]:
        """URL of every configured repo by its `user/repo` id, the vault first."""
        repos: dict[str, str] = {}
        for url in (self.vault.url, *(source.url for source in self.skills)):
            if repos.setdefault(repo_id(url), url) != url:
                raise ValueError(f"two different URLs point to {repo_id(url)}")
        return repos


def repo_id(url: str) -> str:
    """`user/repo` from any git URL: git@host:user/repo.git, https://host/user/repo, a path."""
    parts = [part for part in re.split(r"[/:]", url.removesuffix("/").removesuffix(".git")) if part]
    return "/".join(parts[-2:])


def config_path() -> Path:
    if override := os.environ.get(ENV_VAR):
        return Path(override).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "obsidian-vault-mcp" / "config.json"


def load_config() -> Config:
    path = config_path()
    try:
        return Config.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(
            f"Cannot read {path}: {exc.strerror}. See config.example.json in the repo."
        ) from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'file'}: {e['msg']}" for e in exc.errors()
        )
        raise ConfigError(f"Invalid config in {path}: {problems}") from exc
