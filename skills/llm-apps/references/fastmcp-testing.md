# Testing FastMCP servers

Verified on FastMCP 4.2.6 with pytest-asyncio. The full working pair is in
`examples/mcp_server.py` and `examples/test_mcp_server.py`.

## Default: in-memory client

Pass the server object to `Client`. You get a real MCP protocol round-trip with no subprocess,
port or network. The lifespan runs, schemas are generated and argument validation happens,
just as for a real client.

```toml
# pyproject.toml
[dependency-groups]
dev = ["pytest>=8", "pytest-asyncio>=1", "inline-snapshot"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

```python
# tests/test_server.py
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from my_server.server import mcp


@pytest.fixture
async def client():
    async with Client(mcp) as c:
        yield c


async def test_lists_expected_tools(client):
    names = {t.name for t in await client.list_tools()}
    assert names == {"search_orders", "get_order", "refund_order"}  # exact set: catches accidental exposure


async def test_search_returns_structured_page(client):
    result = await client.call_tool("search_orders", {"customer_email": "a@b.co", "limit": 2})
    assert result.is_error is False
    page = result.structured_content          # plain dict matching the output schema
    assert len(page["items"]) <= 2


async def test_missing_order_is_actionable(client):
    with pytest.raises(ToolError, match="search_orders"):   # error tells the model what to do next
        await client.call_tool("get_order", {"order_id": "nope"})


async def test_schema_bounds_enforced(client):
    with pytest.raises(ToolError):
        await client.call_tool("search_orders", {"customer_email": "a@b.co", "limit": 10_000})
```

`CallToolResult` fields in 4.x are `content`, `structured_content`, `data`, `is_error` and
`meta`. They use snake_case. The camelCase reads (`inputSchema`, `isError`) still work through a
bridge but emit deprecation warnings. On `Tool` objects use `input_schema`.

- `result.data` holds the value rehydrated from the output schema. It is a typed object, which is
  handy for primitives (`assert result.data == 3`).
- `result.structured_content` is the raw dict. Use it for assertions on nested data.
- `call_tool(..., raise_on_error=False)` returns the result with `is_error=True` instead of
  raising, so you can assert on the error text sent to the model.

## What to test (per tool)

| Test | Why |
|---|---|
| Exact tool list | A refactor that exposes an internal helper as a tool is a security bug. |
| Input schema snapshot | Schema drift silently changes model behavior. Snapshot with `inline-snapshot`. |
| Happy path, structured output | The contract the model relies on. |
| Validation errors (bounds, enums, missing args) | Bad args must be rejected before your code runs. |
| Domain errors produce `ToolError` with next-step hint | Models recover only from actionable errors. |
| Pagination terminates with no duplicates | Infinite cursor loops burn tokens. |
| Masked internals | With `mask_error_details=True`, an unexpected exception must not leak the message. |
| Auth: hidden or denied without scope | Scope checks are the permission boundary. |

```python
from inline_snapshot import snapshot

async def test_search_schema_stable(client):
    tool = next(t for t in await client.list_tools() if t.name == "search_orders")
    assert tool.input_schema == snapshot()   # pytest --inline-snapshot=create fills it in
```

```python
async def test_internal_errors_masked(client, monkeypatch):
    from my_server import server
    monkeypatch.setattr(server.repo, "get", lambda _id: 1 / 0)
    result = await client.call_tool("get_order", {"order_id": "o1"}, raise_on_error=False)
    assert result.is_error
    assert "division" not in result.content[0].text
```

## Swapping dependencies

Build the server with a factory, or keep clients in the lifespan, so tests can inject fakes
instead of patching globals:

```python
# server.py
def build_server(repo: OrderRepo, auth=None) -> FastMCP:
    mcp = FastMCP("orders", auth=auth, mask_error_details=True)

    @mcp.tool
    def get_order(order_id: str) -> dict:
        """Get one order by id."""
        order = repo.get(order_id)
        if order is None:
            raise ToolError(f"Order '{order_id}' not found. Call search_orders first.")
        return order.model_dump()

    return mcp

mcp = build_server(SqlOrderRepo.from_env())   # module-level instance for `fastmcp run`
```

```python
# test
@pytest.fixture
async def client():
    async with Client(build_server(FakeRepo({"o1": ...}))) as c:
        yield c
```

## Testing auth

The in-memory transport carries no bearer token. `get_access_token()` returns `None` there, and
tools with `auth=require_scopes(...)` are hidden. To test real auth, run the server over HTTP
on a free port with a `StaticTokenVerifier`:

```python
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.utilities.tests import run_server_async

async def test_refund_requires_scope():
    verifier = StaticTokenVerifier(tokens={
        "reader": {"client_id": "r", "scopes": ["orders:read"]},
        "admin": {"client_id": "a", "scopes": ["orders:read", "orders:refund"]},
    })
    server = build_server(FakeRepo(), auth=verifier)
    async with run_server_async(server) as url:
        async with Client(url, auth="reader") as c:
            assert "refund_order" not in {t.name for t in await c.list_tools()}
        async with Client(url, auth="admin") as c:
            assert "refund_order" in {t.name for t in await c.list_tools()}
```

`Client(url, auth="<token>")` sends `Authorization: Bearer <token>`.

## Manual and integration checks

```bash
uv run fastmcp run src/my_server/server.py --transport http --port 8000 --reload   # dev loop
npx @modelcontextprotocol/inspector                                                # browse tools, call them by hand
claude mcp add my-server -- uv run --directory "$PWD" python -m my_server          # real client
```

The test suite does not cover how a model uses your tools. Check that with a small eval (see
`evals.md`): give a model the tool list and 10-20 realistic tasks, then assert it picks the
right tool with valid arguments. That is how you catch bad names and descriptions.

## Pitfalls

- Async fixtures without `asyncio_mode = "auto"` silently become un-awaited coroutines. Set the
  mode in config rather than decorating every test.
- Testing the Python function directly (`search_orders(...)`) skips schema generation,
  validation, Context injection and error mapping. Always go through `Client`.
- A shared module-level server with mutable state leaks between tests. Use a factory.
- Don't spawn stdio subprocesses in unit tests. They are slow and flaky. Keep one smoke test
  for stdio startup if the entry point is complex.

Sources:
- https://gofastmcp.com/docs/servers/testing.md
- https://gofastmcp.com/docs/clients/client.md
- https://gofastmcp.com/docs/servers/auth/token-verification.md
- https://gofastmcp.com/getting-started/upgrading/from-fastmcp-3.md
