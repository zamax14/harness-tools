"""Minimal but complete FastMCP 4 server: paginated search tool, detail tool, resource, prompt.

Run locally (stdio):      uv run --with "fastmcp>=4" python mcp_server.py
Run over HTTP:            uv run --with "fastmcp>=4" fastmcp run mcp_server.py --transport http --port 8000
Register in Claude Code:  claude mcp add notes -- uv run --with "fastmcp>=4" python /abs/path/mcp_server.py
"""

from typing import Annotated, Literal

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.lifespan import lifespan
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

# Fake data store; in real code this is a DB/HTTP client created in the lifespan.
NOTES = {
    f"n{i}": {"id": f"n{i}", "title": f"Note {i}", "tag": "work" if i % 2 else "home", "body": f"Body of note {i}"}
    for i in range(1, 26)
}


@lifespan
async def app_lifespan(server):
    # Open clients/pools once; yield what tools need; close in finally.
    store = dict(NOTES)
    try:
        yield {"store": store}
    finally:
        store.clear()


mcp = FastMCP("notes", lifespan=app_lifespan, mask_error_details=True)


class NoteSummary(BaseModel):
    id: str
    title: str
    tag: str


class SearchPage(BaseModel):
    items: list[NoteSummary]
    next_cursor: str | None = Field(description="Pass back as `cursor` to get the next page; null when done.")
    total: int


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
async def search_notes(
    ctx: Context,
    query: Annotated[str, Field(description="Case-insensitive substring matched against the title.")] = "",
    tag: Literal["work", "home"] | None = None,
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
    cursor: str | None = None,
) -> SearchPage:
    """Find notes by title and tag. Returns summaries only; call get_note for the full body."""
    store = ctx.lifespan_context["store"]
    hits = [n for n in store.values() if query.lower() in n["title"].lower() and (tag is None or n["tag"] == tag)]
    try:
        start = int(cursor) if cursor else 0
    except ValueError:
        raise ToolError("cursor is invalid; pass the next_cursor value from the previous call or omit it.")
    page = hits[start : start + limit]
    nxt = start + limit
    return SearchPage(
        items=[NoteSummary(**{k: n[k] for k in ("id", "title", "tag")}) for n in page],
        next_cursor=str(nxt) if nxt < len(hits) else None,
        total=len(hits),
    )


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
async def get_note(note_id: str, ctx: Context) -> dict:
    """Get one note's full body by id (ids come from search_notes)."""
    note = ctx.lifespan_context["store"].get(note_id)
    if note is None:
        raise ToolError(f"No note with id '{note_id}'. Use search_notes to find valid ids.")
    return note


@mcp.resource("notes://{note_id}", mime_type="application/json")
def note_resource(note_id: str) -> dict:
    """Read-only view of a note for clients that attach resources as context."""
    if note_id not in NOTES:
        raise ValueError(f"unknown note {note_id}")
    return NOTES[note_id]


@mcp.prompt
def summarize_tag(tag: Literal["work", "home"]) -> str:
    """Prompt template: summarize all notes with a tag."""
    return f"Use search_notes with tag='{tag}', read each with get_note, then summarize them in 5 bullets."


if __name__ == "__main__":
    mcp.run()  # stdio; use mcp.run(transport="http", host="127.0.0.1", port=8000) for HTTP
