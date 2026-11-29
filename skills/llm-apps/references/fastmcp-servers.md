# FastMCP servers (FastMCP 4.x)

Verified against FastMCP 4.2.6 (Nov 2026). Install with `uv add "fastmcp>=4"`. FastMCP 4 is built
on MCP Python SDK v2 and requires `pydantic>=2.12`. If you use it with FastAPI you need
`fastapi>=0.133` (Starlette 1.x).

Use the standalone `fastmcp` package (`from fastmcp import FastMCP`). Do not use the old
`mcp.server.fastmcp.FastMCP` bundled in the low-level SDK. Its API differs (for example
`ctx.request_context.lifespan_context`), and the two must not be mixed.

## Skeleton

```python
from typing import Annotated, Literal

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

mcp = FastMCP(
    "orders",
    instructions="Tools to look up and refund orders. Search first, then act on ids.",
    mask_error_details=True,  # unexpected exceptions become a generic error; ToolError text still passes
)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True), timeout=20)
async def search_orders(
    customer_email: Annotated[str, Field(description="Exact customer email")],
    status: Literal["open", "shipped", "refunded"] | None = None,
    limit: Annotated[int, Field(ge=1, le=50)] = 20,
) -> list[dict]:
    """Find a customer's orders. Use before get_order or refund_order to obtain order ids."""
    ...


if __name__ == "__main__":
    mcp.run()  # stdio by default
```

Rules:
- The docstring becomes the tool description the model reads. Write it for the model: what the
  tool does, when to use it, and what to call next. Leave out implementation notes.
- Type every parameter. FastMCP builds the JSON Schema from the hints. `Literal` gives an enum,
  and `Annotated[..., Field(...)]` adds descriptions and bounds that the server validates before
  your code runs.
- `*args` and `**kwargs` are not supported. A parameter without a default is required.
- Annotate the return type. A Pydantic model, dataclass or dict return gives `structured_content`
  plus an output schema. A primitive return is wrapped as `{"result": ...}`. A bare `list`
  produces no output schema, so prefer `list[Model]` or a page model.
- `def` tools run in a threadpool (`run_in_thread=True` by default). Use `async def` for I/O with
  async clients, and never call blocking I/O inside `async def`.
- Pass `timeout=` (seconds) on tools that call external services. Clients see error `-32000`
  when it expires.

## Errors

```python
from fastmcp.exceptions import ToolError

@mcp.tool
def refund_order(order_id: str, amount_cents: int) -> dict:
    """Refund part or all of an order. Requires an order id from search_orders."""
    order = repo.get(order_id)
    if order is None:
        raise ToolError(f"Order '{order_id}' not found. Call search_orders to get valid ids.")
    if amount_cents > order.total_cents:
        raise ToolError(f"amount_cents ({amount_cents}) exceeds order total ({order.total_cents}).")
    ...
```

- `ToolError` messages always reach the model, even with `mask_error_details=True`. Make them
  actionable and safe, with no secrets, SQL or paths.
- Other exceptions are masked when `mask_error_details=True`. Turn masking on for any server
  that is not purely local.
- For a missing business entity, raise `ToolError`. `NotFoundError` is for missing MCP
  components such as an unknown tool name.
- Bad: `return {"error": "failed"}`. The client sees success, and the model cannot tell what to
  fix.

## Rich results

```python
from fastmcp.tools import ToolResult
from fastmcp.utilities.types import Image

@mcp.tool
def chart(metric: str) -> ToolResult:
    """Render a metric chart."""
    png = render(metric)
    return ToolResult(
        content=[f"Chart for {metric}", Image(data=png, format="png")],
        structured_content={"metric": metric, "points": 120},
        meta={"render_ms": 41},
    )
```

## Hidden server-side parameters

Put anything the model must not control behind dependency injection, not in the schema. That
includes tenant ids, DB sessions and the user identity:

```python
from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_access_token

def current_user_id() -> str:
    token = get_access_token()
    if token is None:
        raise ToolError("Not authenticated.")
    return token.claims["sub"]

@mcp.tool
def my_orders(user_id: str = Depends(current_user_id)) -> list[dict]:
    """List the calling user's orders."""
    ...
```

Anti-pattern: `def my_orders(user_id: str)`. The model, or a prompt-injected document, can then
pass any user's id.

## Resources and prompts

```python
import json
from fastmcp.prompts import Message

@mcp.resource("config://app", mime_type="application/json")
def app_config() -> str:
    return json.dumps({"region": "eu", "version": "1.4"})

@mcp.resource("orders://{order_id}")          # template: {order_id} maps to the parameter
def order_resource(order_id: str) -> dict: ...

@mcp.prompt
def triage(ticket_text: str) -> list[Message]:
    """Triage a support ticket."""
    return [
        Message(f"Classify and draft a reply for this ticket:\n<ticket>\n{ticket_text}\n</ticket>"),
        Message("I will classify it first.", role="assistant"),
    ]
```

- Resources are data the client application attaches. Tools are actions the model chooses. If
  the model has to decide to fetch something, make it a tool, because many clients never
  surface resources to the model.
- In 4.x, templated resources reject `..`, absolute paths and null bytes by default. Exempt a
  parameter only with `ResourceSecurity(exempt_params={...})` and a good reason.

## Context

```python
from fastmcp import Context

@mcp.tool
async def import_rows(uri: str, ctx: Context) -> int:
    await ctx.info(f"importing {uri}")
    rows = await load(uri)
    for i, batch in enumerate(chunks(rows, 500)):
        await save(batch)
        await ctx.report_progress(progress=i + 1, total=len(rows) // 500 + 1)
    return len(rows)
```

- Injection works by type hint (`ctx: Context`) or with `ctx: Context = CurrentContext()` from
  `fastmcp.dependencies`. In helper code, `get_context()` from `fastmcp.server.dependencies`
  raises outside a request.
- All Context methods are async: `debug/info/warning/error`, `report_progress`,
  `read_resource`, `set_state/get_state/delete_state`, `elicit`.
- `ctx.request_id`, `ctx.client_id` and `ctx.session_id` are available. `session_id` raises if
  there is no session.

### Removed or changed in 4.x (do not generate these)

- `ctx.sample()`, `ctx.sample_step()` and `ctx.list_roots()` are gone. Server-initiated sampling
  and roots were removed. If the server needs an LLM, call the provider SDK from the tool.
- `ctx.elicit(...)` now requires `response_type=`, and it raises on `2026-07-28` protocol
  (sessionless) connections. Modern clients use the input-required result pattern instead, so
  don't make a core flow depend on elicitation.
- On sessionless connections, `ctx.set_state` does not persist across calls,
  `Middleware.on_initialize` never runs and there is no session id. Keep tools stateless. Pass
  cursors and ids explicitly.
- `as_proxy` became `create_proxy(target)`. `mount(prefix=...)` became `mount(namespace=...)`.
  `import_server` was replaced by `mount`, which is live composition and runs the child's
  lifespan. `exclude_args=` and `serializer=` are removed, so use `Depends()` for hidden args.
- FastMCP now uses `httpx2`. `except httpx.ConnectError` around FastMCP client calls never
  matches, so catch `httpx2` exceptions.
- Background tasks (`task=True`) need `fastmcp[tasks]` and
  `mcp.add_extension(TasksExtension())`.
- `Client("server.py")` with a bare string path is deprecated. Use `Client(Path("server.py"))`.

## Lifespan: shared clients, pools and models

```python
from fastmcp.server.lifespan import lifespan
import httpx2

@lifespan
async def app_lifespan(server):
    http = httpx2.AsyncClient(base_url="https://api.example.com", timeout=10)
    try:
        yield {"http": http}
    finally:
        await http.aclose()

mcp = FastMCP("svc", lifespan=app_lifespan)

@mcp.tool
async def ping(ctx: Context) -> int:
    return (await ctx.lifespan_context["http"].get("/health")).status_code
```

The lifespan runs once per server, not per client. Lifespans compose with `|`: they enter left
to right and exit in reverse. Never create a DB engine or HTTP client inside each tool call.

## Transports and running

| Command | What it does |
|---|---|
| `mcp.run()` | stdio. Use it for local clients (Claude Code, Desktop, IDEs). |
| `mcp.run(transport="http", host="127.0.0.1", port=8000)` | Streamable HTTP at `/mcp`. |
| `fastmcp run server.py --transport http --port 8000 --reload` | CLI. Finds `mcp`/`server`/`app` objects. |
| `mcp.http_app()` | ASGI app for uvicorn or for mounting. |
| `mcp.http_app(stateless_http=True)` | Horizontal scaling without sticky sessions. |

stdio rule: never `print()` to stdout in a stdio server, because stdout is the protocol channel
and stray output corrupts it. Log to stderr (`logging` defaults to stderr) or through
`ctx.info`.

Bind HTTP servers to `127.0.0.1` unless they sit behind auth and a proxy.

### Mount into an existing FastAPI app

```python
from fastapi import FastAPI

mcp_app = mcp.http_app(path="/")              # path "/" because we mount at /mcp
api = FastAPI(lifespan=mcp_app.lifespan)      # required: starts the MCP session manager
api.mount("/mcp", mcp_app)
```

If FastAPI already has a lifespan, combine them by entering `mcp_app.lifespan(app)` inside your
own lifespan context manager. If you forget the lifespan, every MCP request fails.

Health checks: `@mcp.custom_route("/health", methods=["GET"])`. Custom routes are not protected
by auth, so expose nothing sensitive on them.

CORS is only needed if browser JS connects directly. If so, allow the `mcp-protocol-version`,
`mcp-session-id`, `Authorization`, `mcp-method` and `mcp-name` headers, expose
`mcp-session-id`, and list exact origins.

## Auth (HTTP only; stdio inherits the local user)

```python
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.auth import require_scopes

verifier = JWTVerifier(
    jwks_uri="https://auth.example.com/.well-known/jwks.json",
    issuer="https://auth.example.com",
    audience="orders-mcp",
)
mcp = FastMCP("orders", auth=verifier)

@mcp.tool(auth=require_scopes("orders:refund"))
def refund_order(order_id: str, amount_cents: int) -> dict: ...
```

| Situation | Provider |
|---|---|
| Your IdP issues JWTs and clients already have tokens | `JWTVerifier` (token verification) |
| Clients must log in via OAuth with an IdP that supports DCR | `RemoteAuthProvider` |
| IdP without DCR (GitHub, Google, Azure) | `OAuthProxy` / built-in provider classes |
| Local dev and tests | `StaticTokenVerifier(tokens={...})`. Never use it in production. |

- Inside tools, `get_access_token()` returns an `AccessToken` (`client_id`, `scopes`, `subject`,
  `claims`) or `None`.
- Authorization helpers: `require_scopes(...)`, `require_roles(...)`, `restrict_tag(...)` from
  `fastmcp.server.auth`. Pass them as `auth=` on the decorator.
- Check authorization per tool or with middleware, never inside the prompt.

## Middleware (cross-cutting concerns)

```python
from fastmcp.server.middleware.error_handling import ErrorHandlingMiddleware
from fastmcp.server.middleware.timing import TimingMiddleware
from fastmcp.server.middleware.rate_limiting import RateLimitingMiddleware

mcp.add_middleware(ErrorHandlingMiddleware())
mcp.add_middleware(TimingMiddleware())
mcp.add_middleware(RateLimitingMiddleware(max_requests_per_second=5))
```

Custom middleware subclasses `fastmcp.server.middleware.Middleware` and overrides hooks like
`on_call_tool(self, context, call_next)` and `on_list_tools`. Use it for audit logging, per-tenant
tool filtering and quotas. Keep business logic out of it.

## Composition and visibility

- `parent.mount(child, namespace="billing")` composes servers live, and child tools appear as
  `billing_<name>`. Use it to split a large server by domain.
- `mcp.disable(tags={"admin"})` or `mcp.enable(tags={"readonly"}, only=True)` controls what is
  exposed per deployment. Fewer visible tools means better tool selection by the model.
- `FastMCP.from_openapi(...)` / `OpenAPIProvider` can wrap an HTTP API automatically, but
  auto-generated tools mirror REST endpoints, not agent tasks. Curate them (see
  `tool-design.md`) before shipping.

## Register with a client

```bash
claude mcp add orders -- uv run --directory /abs/path/orders-mcp python -m orders_mcp   # stdio
claude mcp add --transport http orders https://mcp.example.com/mcp                      # remote
```

Keep the server a normal package (`src/<pkg>/server.py`, `pyproject.toml` with
`[project.scripts]`). Then `uvx <pkg>` works for users.

## Checklist

- [ ] Every tool has a model-facing docstring, typed params with bounds, and a typed return.
- [ ] Read-only tools have `readOnlyHint=True`. Destructive tools are marked `destructiveHint=True`
      and gated by scopes or human approval.
- [ ] `mask_error_details=True` is set, and every expected failure raises an actionable `ToolError`.
- [ ] List tools paginate (`limit` + `cursor`) and return summaries, not full records.
- [ ] Clients and pools come from the lifespan. Nothing heavy runs at import time.
- [ ] stdio servers never print to stdout.
- [ ] HTTP servers have auth, bind to localhost or sit behind a proxy, and set `stateless_http=True`
      when load-balanced.
- [ ] In-memory tests cover listing, happy path, validation errors and auth (`fastmcp-testing.md`).

Sources:
- https://gofastmcp.com/docs/servers/tools.md
- https://gofastmcp.com/docs/servers/resources.md
- https://gofastmcp.com/docs/servers/prompts.md
- https://gofastmcp.com/docs/servers/context.md
- https://gofastmcp.com/docs/servers/lifespan.md
- https://gofastmcp.com/docs/deployment/running-server.md
- https://gofastmcp.com/docs/deployment/http.md
- https://gofastmcp.com/docs/servers/auth/token-verification.md
- https://gofastmcp.com/getting-started/upgrading/from-fastmcp-3.md
- https://pypi.org/project/fastmcp/
