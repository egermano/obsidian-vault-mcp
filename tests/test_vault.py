import asyncio

import pytest
from fastmcp.exceptions import ToolError

PIPELINE = "---\ntags: [obg]\ndate: 2026-01-02\n---\n# Pipeline\nVídeo sobre MCP\nfim\n"


@pytest.fixture
def vault(remote, configure):
    vault = remote("vault").commit(
        {
            "Projetos/OBG/Pipeline.md": PIPELINE,
            "Projetos/A/README.md": "read A\n",
            "Projetos/B/README.md": "read B\n",
            "Áreas/Reflexão nº 1.md": "MCP e mcp\nAÇÃO\nmais mcp\n",
            "broken.md": "---\na: [\n---\nquebrado\n",
            "long.md": "x " * 500 + "agulha" + " y" * 500 + "\n",
            "image.png": b"\x89PNG\0\0mcp",
            ".obsidian/plugin.js": "mcp\n",
            "dash.md": "use --force aqui\n",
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
    assert paths(result) == ["Áreas/Reflexão nº 1.md", "Projetos/OBG/Pipeline.md"]
    assert result["files"][1] == {
        "path": "Projetos/OBG/Pipeline.md",
        "name": "Pipeline",
        "frontmatter": {"tags": ["obg"], "date": "2026-01-02"},
        "size_bytes": len(PIPELINE.encode()),
        "match_count": 1,
        "snippets": [{"line": 6, "text": "Vídeo sobre MCP"}],
    }


async def test_every_grep_path_opens_with_get(vault, client):
    for pattern in ("mcp", "read", "agulha"):
        for path in paths(await grep(client, pattern)):
            assert await get(client, path) == (vault.path / path).read_text()


async def test_grep_options(vault, client):
    assert paths(await grep(client, "ação")) == ["Áreas/Reflexão nº 1.md"]
    assert paths(await grep(client, "ação", case_sensitive=True)) == []
    assert paths(await grep(client, "V.deo|force", regex=True)) == [
        "Projetos/OBG/Pipeline.md",
        "dash.md",
    ]
    assert paths(await grep(client, "V.deo")) == []
    assert paths(await grep(client, "mcp", path="Projetos/")) == ["Projetos/OBG/Pipeline.md"]
    assert paths(await grep(client, "read", path="*.md")) == [
        "Projetos/A/README.md",
        "Projetos/B/README.md",
    ]
    assert paths(await grep(client, "--force")) == ["dash.md"]
    [file] = (await grep(client, "sobre", context=1))["files"]
    assert file["snippets"] == [{"line": 6, "text": "# Pipeline\nVídeo sobre MCP\nfim"}]


async def test_grep_limits(vault, client):
    result = await grep(client, "mcp", max_files=1)
    assert (result["total_files"], len(result["files"]), result["truncated"]) == (2, 1, True)

    [file] = (await grep(client, "agulha"))["files"]
    text = file["snippets"][0]["text"]
    assert "agulha" in text
    assert len(text) <= 302

    vault.commit({"many.md": "zebra\n" * 10})
    [file] = (await grep(client, "zebra"))["files"]
    assert (file["match_count"], len(file["snippets"])) == (10, 3)


async def test_grep_without_results_or_with_bad_input(vault, client):
    assert await grep(client, "inexistente") == {
        "total_files": 0,
        "truncated": False,
        "files": [],
    }
    assert "frontmatter" not in (await grep(client, "quebrado"))["files"][0]
    with pytest.raises(ToolError, match="non-empty"):
        await grep(client, " ")
    with pytest.raises(ToolError):
        await grep(client, "(", regex=True)


@pytest.mark.parametrize(
    "name", ["Pipeline", "Pipeline.md", "pipeline", "OBG/Pipeline", "Projetos/OBG/Pipeline"]
)
async def test_get_by_name(vault, client, name):
    assert await get(client, name) == PIPELINE


async def test_get_ignores_case_and_accents(vault, client):
    assert (await get(client, "reflexao Nº 1")).startswith("MCP e mcp")


async def test_get_lists_candidates_for_a_repeated_name(vault, client):
    with pytest.raises(ToolError) as error:
        await get(client, "README")
    assert "Projetos/A/README.md" in str(error.value)
    assert "Projetos/B/README.md" in str(error.value)


async def test_get_part_of_a_file(vault, client):
    assert await get(client, "Pipeline", offset=5, limit=2) == "# Pipeline\nVídeo sobre MCP"


async def test_get_errors(vault, client):
    with pytest.raises(ToolError, match="binary"):
        await get(client, "image.png")
    with pytest.raises(ToolError, match="Projetos/OBG/Pipeline.md"):
        await get(client, "Pipelin")
    with pytest.raises(ToolError, match="No file named"):
        await get(client, "../../etc/passwd")


async def test_next_call_sees_the_new_main(vault, client):
    await get(client, "Pipeline")
    vault.commit({"Projetos/OBG/Pipeline.md": "novo\n"})
    assert await get(client, "Pipeline") == "novo\n"
    # A rewritten branch counts too.
    vault.git("commit", "-q", "--amend", "-m", "y")
    (vault.path / "Projetos/OBG/Pipeline.md").write_text("reescrito\n")
    vault.git("commit", "-q", "-a", "--amend", "-m", "z")
    assert await get(client, "Pipeline") == "reescrito\n"


async def test_other_branches_are_ignored(vault, client):
    vault.git("checkout", "-q", "-b", "draft")
    vault.commit({"Projetos/OBG/Pipeline.md": "rascunho\n"})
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
