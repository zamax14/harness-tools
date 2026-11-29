# Extensibility and decoupling patterns

Mechanisms that let code grow without editing the core: publish/subscribe for events,
pipelines and middleware for ordered processing, plugins and registries for adding
implementations by key. All three trade explicit calls for indirection, so each needs a reason.

---

## Publish/Subscribe

**Intent.** Producers publish messages to a topic; any number of subscribers receive them; neither
side knows the other.

**Use when.** Several independent consumers react to the same event (send email, update search
index, record analytics), possibly in other processes or services.

**Skip when.** One consumer in the same process: call the function. In-process only: observer
(see `behavioral.md`). Pub/sub adds delivery semantics you must design for: at-least-once
delivery means duplicates, so handlers must be idempotent; ordering is per partition at best.

```python
# Redis pub/sub (fire-and-forget, no persistence). For durable delivery use Redis Streams,
# NATS JetStream, Kafka, or a cloud queue.
import redis.asyncio as redis

async def publish(r: redis.Redis, event: OrderPlaced) -> None:
    await r.publish("orders.placed", event.model_dump_json())

async def subscribe(r: redis.Redis) -> None:
    async with r.pubsub() as ps:
        await ps.subscribe("orders.placed")
        async for msg in ps.listen():
            if msg["type"] == "message":
                await handle(OrderPlaced.model_validate_json(msg["data"]))
```

```typescript
// In-process typed bus for a single service; swap for a broker when it crosses processes.
type Events = { "order.placed": { orderId: string }; "user.signed_up": { email: string } };
type Handler<K extends keyof Events> = (e: Events[K]) => void | Promise<void>;

const subs = new Map<keyof Events, Set<(e: never) => unknown>>();

export function on<K extends keyof Events>(k: K, h: Handler<K>): () => void {
  const set = subs.get(k) ?? new Set();
  subs.set(k, set.add(h as (e: never) => unknown));
  return () => set.delete(h as (e: never) => unknown); // always hand back an unsubscribe
}

export async function emit<K extends keyof Events>(k: K, e: Events[K]): Promise<void> {
  const hs = [...(subs.get(k) ?? [])] as Handler<K>[];
  await Promise.allSettled(hs.map((h) => h(e))); // one failing subscriber does not stop others
}
```

Pitfall: publishing an event after a DB commit from the same function loses events when the
process dies between the two. Use the transactional outbox (`resilience.md`).

**In the wild.** Kafka, NATS, Redis, Google Pub/Sub, AWS SNS/EventBridge, PostgreSQL
`LISTEN/NOTIFY`, `BroadcastChannel` in browsers, MCP notifications.

---

## Pipeline / Middleware

**Intent.** Process data or requests through an ordered list of composable stages; each stage has
the same signature.

**Use when.** Transformations or cross-cutting request concerns (auth, CORS, compression, tracing)
that you want to add, remove and reorder.

**Skip when.** Fixed linear steps in one place: plain function calls. Simpler form first: a list
of functions and a loop, or method chaining (Polars, pandas `.pipe`).

```python
# Data pipeline: function composition, typed.
from functools import reduce
from collections.abc import Callable

type Step = Callable[[pl.LazyFrame], pl.LazyFrame]

def pipeline(*steps: Step) -> Step:
    return lambda lf: reduce(lambda acc, step: step(acc), steps, lf)

clean = pipeline(drop_nulls, normalize_names, dedupe)
result = clean(pl.scan_parquet("raw/*.parquet")).collect()
# Polars itself: lf.pipe(drop_nulls).pipe(dedupe) -- same idea.
```

```python
# Request middleware: pure ASGI is preferred over BaseHTTPMiddleware (which breaks contextvars
# propagation and wraps streaming responses).
class TimingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        t0 = time.perf_counter()
        try:
            await self.app(scope, receive, send)
        finally:
            log.info("%s %s %.1fms", scope["method"], scope["path"], (time.perf_counter() - t0) * 1e3)

app.add_middleware(TimingMiddleware)
```

```typescript
// Express 5: async handlers that throw or reject call next(err) automatically.
app.use(async (req, res, next) => {
  const t0 = performance.now();
  res.on("finish", () => log.info(`${req.method} ${req.path} ${res.statusCode} ${performance.now() - t0}ms`));
  next();
});
app.use((err: Error, _req: Request, res: Response, _next: NextFunction) => {
  res.status(500).json({ error: "internal" }); // 4-arg signature marks the error handler
});
```

Ordering matters: in Starlette the `middleware=[...]` list runs top to bottom (first is outermost);
`app.add_middleware` prepends, so the last one added is outermost. Put error handling and tracing
outermost, auth before business logic.

**In the wild.** Starlette/FastAPI, Express/Koa/Hono, Next.js `middleware.ts`, scikit-learn
`Pipeline`, LangChain Runnables (`prompt | model | parser`) and v1 agent middleware, Unix pipes,
Redux middleware, `httpx` event hooks.

---

## Plugin / Registry

**Intent.** Let code register implementations under a key at import or install time, and look them
up by key, so new behavior is added without editing the core.

**Use when.** Third parties (or other packages in a monorepo) add commands, tools, exporters,
or hooks; or a decorator-based registration reads better than a central dict.

**Skip when.** All implementations live in your repo and the list is short: a literal dict is
clearer and greppable. Import-time registration depends on the module being imported; forgetting
the import silently drops the plugin.

```python
# Decorator registry.
from collections.abc import Callable

TOOLS: dict[str, Callable[..., object]] = {}

def tool[F: Callable[..., object]](fn: F) -> F:
    if fn.__name__ in TOOLS:
        raise ValueError(f"duplicate tool {fn.__name__!r}")
    TOOLS[fn.__name__] = fn
    return fn

@tool
def word_count(text: str) -> int:
    return len(text.split())

# Installed-package plugins via entry points (pyproject: [project.entry-points."myapp.plugins"]).
from importlib.metadata import entry_points
plugins = {ep.name: ep.load() for ep in entry_points(group="myapp.plugins")}
```

```typescript
// Vite-style plugin: an object of optional hooks the host calls in order.
interface Plugin { name: string; transform?(code: string, id: string): string | null }

export function runTransforms(plugins: Plugin[], code: string, id: string): string {
  for (const p of plugins) code = p.transform?.(code, id) ?? code;
  return code;
}
```

For hook-based plugin systems in Python with many plugins and hook ordering, use `pluggy`
(the engine behind pytest): `HookspecMarker`, `HookimplMarker`, `PluginManager.add_hookspecs`,
`register`, `load_setuptools_entrypoints`.

**In the wild.** pytest plugins (pluggy), FastMCP `@mcp.tool`, FastAPI routers
(`@router.get`), Click command groups, Vite/Rollup/ESLint plugins, Python entry points
(`console_scripts`), `codecs.register`, `functools.singledispatch.register`.

---

Sources:
- https://starlette.dev/middleware/
- https://expressjs.com/en/guide/error-handling.html
- https://docs.python.org/3/library/importlib.metadata.html#entry-points
- https://pluggy.readthedocs.io/en/stable/
- https://redis.readthedocs.io/en/stable/advanced_features.html#publish-subscribe
- https://docs.pola.rs/api/python/stable/reference/lazyframe/api/polars.LazyFrame.pipe.html
- https://vite.dev/guide/api-plugin
- https://docs.langchain.com/oss/python/langchain/middleware/custom
