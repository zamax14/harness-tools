"""In-memory tests for mcp_server.py (no subprocess, no network).

Run: uv run --with "fastmcp>=4" --with pytest --with pytest-asyncio pytest -q -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function test_mcp_server.py
"""

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from mcp_server import mcp


@pytest.fixture
async def client():
    async with Client(mcp) as c:  # passing the server object = in-memory transport, lifespan runs
        yield c


async def test_tools_are_listed_with_schema(client):
    tools = {t.name: t for t in await client.list_tools()}
    assert {"search_notes", "get_note"} <= tools.keys()
    assert tools["search_notes"].input_schema["properties"]["limit"]["maximum"] == 50


async def test_search_paginates_until_done(client):
    seen, cursor = [], None
    while True:
        args = {"tag": "work", "limit": 5} | ({"cursor": cursor} if cursor else {})
        page = (await client.call_tool("search_notes", args)).structured_content
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 13


async def test_unknown_note_gives_actionable_error(client):
    with pytest.raises(ToolError, match="search_notes"):
        await client.call_tool("get_note", {"note_id": "nope"})


async def test_invalid_args_are_rejected(client):
    with pytest.raises(ToolError):
        await client.call_tool("search_notes", {"limit": 500})


async def test_resource_and_prompt(client):
    contents = await client.read_resource("notes://n1")
    assert '"Note 1"' in contents[0].text
    prompt = await client.get_prompt("summarize_tag", {"tag": "work"})
    assert "search_notes" in prompt.messages[0].content.text
