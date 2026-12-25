import json

import pytest
from conftest import skill

HOOK = "skill://two/hook/SKILL.md"


@pytest.fixture
def repos(remote, configure):
    vault = remote("vault").commit({"a.md": "a"})
    one = remote("one").commit(
        {
            "README.md": "not a skill",
            "skills/xp/SKILL.md": skill("xp", "Pair programming."),
            "skills/xp/references/roles.md": "Papéis\n",
            "skills/xp/assets/logo.png": b"\x89PNG\0",
            "skills/wrong-folder/SKILL.md": skill("other-name"),
            "skills/no-frontmatter/SKILL.md": "nothing",
        }
    )
    two = remote("two").commit(
        {"skills/xp/SKILL.md": skill("xp", "Another."), "skills/hook/SKILL.md": skill("hook")}
    )
    configure(vault, one=one, two=two)
    return one, two


async def test_skills_extension(repos, client):
    entries = {str(e.uri): e.frontmatter.description for e in await client.list_skills()}
    # Invalid skills are skipped, and equal names in two repos do not collide.
    assert entries == {
        "skill://one/xp/SKILL.md": "Pair programming.",
        "skill://two/xp/SKILL.md": "Another.",
        HOOK: "Does things.",
    }
    # read_skill checks each file's size and SHA-256 against the manifest.
    downloaded = await client.read_skill("skill://one/xp/SKILL.md")
    assert downloaded.files["references/roles.md"] == "Papéis\n".encode()
    assert downloaded.files["assets/logo.png"] == b"\x89PNG\0"


async def test_tool_only_clients(repos, client):
    listed = json.loads((await client.call_tool("list_resources", {})).content[0].text)
    descriptions = {item.get("uri"): item.get("description") for item in listed}
    assert descriptions["skill://one/xp/SKILL.md"] == "Pair programming."
    result = await client.call_tool("read_resource", {"uri": "skill://one/xp/references/roles.md"})
    assert "Papéis" in result.content[0].text


async def test_next_request_sees_the_new_main(repos, client):
    _, two = repos
    await client.list_skills()
    two.commit({"skills/hook/SKILL.md": skill("hook", "Changed.")})
    entries = {str(e.uri): e.frontmatter.description for e in await client.list_skills()}
    assert entries[HOOK] == "Changed."


async def test_one_unreachable_source_does_not_hide_the_others(repos, client):
    one, _ = repos
    one.path.rename(one.path.with_name("gone"))
    assert {str(e.uri) for e in await client.list_skills()} == {"skill://two/xp/SKILL.md", HOOK}


async def test_repo_that_is_a_single_skill(remote, configure, client):
    solo = remote("solo").commit({"SKILL.md": skill("solo"), "notes.md": "n"})
    configure(solo, mine=solo)
    [entry] = await client.list_skills()
    assert str(entry.uri) == "skill://mine/solo/SKILL.md"
    assert set((await client.read_skill(entry.uri)).files) == {"SKILL.md", "notes.md"}


async def test_no_skill_sources(remote, configure, client):
    configure(remote("vault").commit({"a.md": "a"}))
    assert await client.list_skills() == []


async def test_tools(client):
    tools = {tool.name for tool in await client.list_tools()}
    assert tools == {"grep", "get", "list_resources", "read_resource"}
