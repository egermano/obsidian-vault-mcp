import asyncio

import pytest
from fastmcp.exceptions import ToolError

from obsidian_vault_mcp.config import repo_id

PIPELINE = "---\ntags: [web]\ndate: 2026-01-02\n---\n# Pipeline\nVideo about MCP\nend\n"


@pytest.fixture
def vault(remote, configure):
    vault = remote("vault").commit(
        {
            "Projects/Website/Pipeline.md": PIPELINE,
            "Projects/A/README.md": "read A\n",
            "Projects/B/README.md": "read B\n",
            "Café/Résumé nº 1.md": "MCP and mcp\nÉCLAIR\nmore mcp\n",
            "broken.md": "---\na: [\n---\nunparsed\n",
            "long.md": "x " * 500 + "needle" + " y" * 500 + "\n",
            "image.png": b"\x89PNG\0\0mcp",
            ".obsidian/plugin.js": "mcp\n",
            "dash.md": "use --force here\n",
        }
    )
    configure(vault)
    return vault


async def grep(client, pattern, **kwargs):
    return (await client.call_tool("grep", {"pattern": pattern, **kwargs})).data


async def get(client, name, **kwargs):
    return (await client.call_tool("get", {"name": name, **kwargs})).content[0].text


def paths(result):
    return [file["path"] for file in result["files"]]


async def test_grep_returns_metadata_and_snippets(vault, client):
    result = await grep(client, "MCP")
    assert result["total_files"] == 2
    assert result["truncated"] is False
    # Most matches first; .obsidian and binaries are left out.
    assert paths(result) == ["Café/Résumé nº 1.md", "Projects/Website/Pipeline.md"]
    assert result["files"][1] == {
        "repo": repo_id(str(vault.path)),
        "path": "Projects/Website/Pipeline.md",
        "name": "Pipeline",
        "frontmatter": {"tags": ["web"], "date": "2026-01-02"},
        "size_bytes": len(PIPELINE.encode()),
        "match_count": 1,
        "snippets": [{"line": 6, "text": "Video about MCP"}],
    }


async def test_every_grep_path_opens_with_get(vault, client):
    for pattern in ("mcp", "read", "needle"):
        for path in paths(await grep(client, pattern)):
            assert await get(client, path) == (vault.path / path).read_text()


async def test_grep_options(vault, client):
    assert paths(await grep(client, "éclair")) == ["Café/Résumé nº 1.md"]
    assert paths(await grep(client, "éclair", case_sensitive=True)) == []
    assert paths(await grep(client, "V.deo|force", regex=True)) == [
        "Projects/Website/Pipeline.md",
        "dash.md",
    ]
    assert paths(await grep(client, "V.deo")) == []
    assert paths(await grep(client, "mcp", path="Projects/")) == ["Projects/Website/Pipeline.md"]
    assert paths(await grep(client, "read", path="*.md")) == [
        "Projects/A/README.md",
        "Projects/B/README.md",
    ]
    assert paths(await grep(client, "--force")) == ["dash.md"]
    [file] = (await grep(client, "about", context=1))["files"]
    assert file["snippets"] == [{"line": 6, "text": "# Pipeline\nVideo about MCP\nend"}]


async def test_grep_limits(vault, client):
    result = await grep(client, "mcp", max_files=1)
    assert (result["total_files"], len(result["files"]), result["truncated"]) == (2, 1, True)

    [file] = (await grep(client, "needle"))["files"]
    text = file["snippets"][0]["text"]
    assert "needle" in text
    assert len(text) <= 302

    vault.commit({"many.md": "zebra\n" * 10})
    [file] = (await grep(client, "zebra"))["files"]
    assert (file["match_count"], len(file["snippets"])) == (10, 3)


async def test_grep_without_results_or_with_bad_input(vault, client):
    assert await grep(client, "nonexistent") == {
        "total_files": 0,
        "files_by_repo": {repo_id(str(vault.path)): 0},
        "truncated": False,
        "files": [],
    }
    assert "frontmatter" not in (await grep(client, "unparsed"))["files"][0]
    with pytest.raises(ToolError, match="non-empty"):
        await grep(client, " ")
    with pytest.raises(ToolError):
        await grep(client, "(", regex=True)


@pytest.mark.parametrize(
    "name", ["Pipeline", "Pipeline.md", "pipeline", "Website/Pipeline", "Projects/Website/Pipeline"]
)
async def test_get_by_name(vault, client, name):
    assert await get(client, name) == PIPELINE


async def test_get_ignores_case_and_accents(vault, client):
    assert (await get(client, "resume Nº 1")).startswith("MCP and mcp")


async def test_get_lists_candidates_for_a_repeated_name(vault, client):
    with pytest.raises(ToolError) as error:
        await get(client, "README")
    assert "Projects/A/README.md" in str(error.value)
    assert "Projects/B/README.md" in str(error.value)


async def test_get_part_of_a_file(vault, client):
    assert await get(client, "Pipeline", offset=5, limit=2) == "# Pipeline\nVideo about MCP"


async def test_get_errors(vault, client):
    with pytest.raises(ToolError, match="binary"):
        await get(client, "image.png")
    with pytest.raises(ToolError, match="Projects/Website/Pipeline.md"):
        await get(client, "Pipelin")
    with pytest.raises(ToolError, match="No file named"):
        await get(client, "../../etc/passwd")


async def test_next_call_sees_the_new_main(vault, client):
    await get(client, "Pipeline")
    vault.commit({"Projects/Website/Pipeline.md": "new\n"})
    assert await get(client, "Pipeline") == "new\n"
    # A rewritten branch counts too.
    vault.git("commit", "-q", "--amend", "-m", "y")
    (vault.path / "Projects/Website/Pipeline.md").write_text("rewritten\n")
    vault.git("commit", "-q", "-a", "--amend", "-m", "z")
    assert await get(client, "Pipeline") == "rewritten\n"


async def test_other_branches_are_ignored(vault, client):
    vault.git("checkout", "-q", "-b", "draft")
    vault.commit({"Projects/Website/Pipeline.md": "draft text\n"})
    assert await get(client, "Pipeline") == PIPELINE


async def test_unreachable_remote_is_an_error_not_old_content(vault, client):
    await get(client, "Pipeline")
    vault.path.rename(vault.path.with_name("gone"))
    with pytest.raises(ToolError, match="Could not fetch main"):
        await get(client, "Pipeline")


async def test_repo_without_main(remote, configure, client):
    other = remote("other").commit({"a.md": "a"})
    other.git("branch", "-m", "master")
    configure(other)
    with pytest.raises(ToolError, match="has no main branch"):
        await get(client, "a")


async def test_urls_cannot_run_commands(tmp_path, configure, client):
    configure(f"ext::touch {tmp_path}/pwned")
    with pytest.raises(ToolError, match="not allowed"):
        await get(client, "a")
    configure("--upload-pack=touch")
    with pytest.raises(ToolError, match="Invalid config"):
        await get(client, "a")
    assert not (tmp_path / "pwned").exists()


async def test_credentials_in_urls_stay_out_of_errors(configure, client):
    configure("file://bob:s3cret@localhost/nope")
    with pytest.raises(ToolError) as error:
        await get(client, "a")
    assert "s3cret" not in str(error.value)


async def test_missing_config(client):
    with pytest.raises(ToolError, match="Cannot read"):
        await get(client, "a")


async def test_concurrent_calls(vault, client):
    results = await asyncio.gather(*(get(client, "Pipeline") for _ in range(10)))
    assert results == [PIPELINE] * 10


async def test_cache_holds_no_extracted_files(vault, client, tmp_path):
    await get(client, "Pipeline")
    assert not list((tmp_path / "cache").rglob("*.md"))


@pytest.fixture
def playbooks(vault, remote, configure):
    playbooks = remote("playbooks").commit(
        {
            "playbooks/launch.md": "hook mcp\n",
            "Projects/A/README.md": "other read\n",
            "skills/xp/SKILL.md": "---\nname: xp\ndescription: d\n---\n",
        }
    )
    configure(vault, pb=playbooks)
    return playbooks


async def test_grep_always_searches_every_repo(vault, playbooks, client):
    result = await grep(client, "mcp")
    ours, theirs = repo_id(str(vault.path)), repo_id(str(playbooks.path))
    assert result["files_by_repo"] == {ours: 2, theirs: 1}
    assert {(f["repo"], f["path"]) for f in result["files"]} == {
        (ours, "Café/Résumé nº 1.md"),
        (ours, "Projects/Website/Pipeline.md"),
        (theirs, "playbooks/launch.md"),
    }
    # A repo with fewer matches still gets its place when results are cut.
    result = await grep(client, "mcp", max_files=2)
    assert {f["repo"] for f in result["files"]} == {ours, theirs}
    assert result["truncated"] is True


async def test_get_from_another_repo(vault, playbooks, client):
    ours, theirs = repo_id(str(vault.path)), repo_id(str(playbooks.path))
    assert await get(client, "launch") == "hook mcp\n"
    path = "Projects/A/README.md"
    assert await get(client, path, repo=ours) == "read A\n"
    assert await get(client, path, repo=theirs) == "other read\n"
    with pytest.raises(ToolError) as error:
        await get(client, path)
    assert ours in str(error.value)
    assert theirs in str(error.value)
    with pytest.raises(ToolError, match="No file named"):
        await get(client, "Pipeline", repo=theirs)
    with pytest.raises(ToolError, match="Unknown repo"):
        await get(client, path, repo="someone/else")


async def test_unavailable_repo_is_reported(vault, playbooks, client):
    theirs = repo_id(str(playbooks.path))
    playbooks.path.rename(playbooks.path.with_name("gone"))
    result = await grep(client, "mcp")
    assert result["total_files"] == 2
    assert list(result["unavailable_repos"]) == [theirs]
    assert await get(client, "Pipeline") == PIPELINE
    with pytest.raises(ToolError, match="Could not search"):
        await get(client, "launch")


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:user/repo.git",
        "https://github.com/user/repo",
        "https://github.com/user/repo.git/",
        "ssh://git@host:2222/user/repo.git",
        "gh:user/repo",
    ],
)
def test_repo_id(url):
    assert repo_id(url) == "user/repo"


async def test_two_hosts_with_the_same_repo_id(configure, client):
    configure("git@a.example:user/repo", other="git@b.example:user/repo")
    with pytest.raises(ToolError, match="two different URLs"):
        await get(client, "a")
