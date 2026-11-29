# Health checks: liveness, readiness, startup

## 1. Three questions, three probes

| Probe | Question | Checks | On failure the orchestrator... |
|---|---|---|---|
| Liveness (`/livez` or `/healthz`) | Is the process stuck beyond recovery? | Nothing external. Event loop responds. | **Restarts** the container |
| Readiness (`/readyz`) | Can it serve traffic right now? | DB ping, required caches/queues, warm-up done, not draining | **Removes it from load balancing** (no restart) |
| Startup (`/startupz` or reuse readiness) | Has slow initialization finished? | Migrations checked, model loaded | Delays liveness/readiness until it passes |

The most common outage-amplifying mistake:

```python
# BAD: liveness depends on the database.
# DB blips for 20 s -> every replica fails liveness -> all restart at once ->
# cold starts stampede the DB -> outage gets longer.
@app.get("/healthz")
async def healthz(db: SessionDep):
    await db.execute(text("SELECT 1"))
    return {"status": "ok"}
```

Liveness must only fail when a restart would fix it. A dead dependency is not fixed by
restarting you.

## 2. FastAPI implementation

```python
# app/api/health.py
import asyncio
import time

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import text

router = APIRouter(tags=["health"], include_in_schema=False)


@router.get("/livez")
async def livez() -> dict[str, str]:
    # If this coroutine runs, the event loop is alive. That is all liveness means.
    return {"status": "ok"}


async def _check(name: str, coro, timeout: float = 1.0) -> tuple[str, bool, float]:
    start = time.perf_counter()
    try:
        async with asyncio.timeout(timeout):
            await coro
        ok = True
    except Exception:          # boundary: any failure means "not ready", details go to logs
        ok = False
    return name, ok, round((time.perf_counter() - start) * 1000, 1)


@router.get("/readyz")
async def readyz(request: Request, response: Response) -> dict:
    state = request.app.state
    if getattr(state, "draining", False):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "draining"}

    async def db_ping():
        async with state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def redis_ping():
        await state.redis.ping()

    results = await asyncio.gather(
        _check("database", db_ping()),
        _check("redis", redis_ping()),
    )
    ok = all(r[1] for r in results)
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if ok else "unavailable",
        "checks": {name: {"ok": passed, "ms": ms} for name, passed, ms in results},
    }
```

Wire-up with graceful shutdown:

```python
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    app.state.redis = Redis.from_url(settings.redis_url)
    app.state.draining = False
    yield
    app.state.draining = True          # readiness flips to 503 first
    await app.state.redis.aclose()
    await app.state.engine.dispose()

app = FastAPI(lifespan=lifespan)
app.include_router(health.router)
```

Rules:

- Each dependency check has its own short timeout (<= 1 s) and checks run concurrently, so the
  probe answers well within the orchestrator's probe timeout.
- Check only **hard** dependencies. If the app can serve degraded without the recommendation
  service, that service does not belong in readiness; report it via metrics instead.
- Do not run expensive queries; `SELECT 1` through the pool also validates pool health.
- Probe endpoints need no auth, are excluded from tracing and access logs
  (`OTEL_PYTHON_FASTAPI_EXCLUDED_URLS`), and are not in the OpenAPI schema.
- Do not expose dependency hostnames, versions, or error messages on a public health endpoint.
  Return names and booleans; log the details. If the endpoint is internet-facing, serve
  details only on an internal port.
- Cache the readiness result for a second or two if probes are very frequent and checks are
  not free.

## 3. Kubernetes probe config

```yaml
containers:
  - name: api
    ports: [{ containerPort: 8000 }]
    startupProbe:
      httpGet: { path: /readyz, port: 8000 }
      periodSeconds: 2
      failureThreshold: 30        # allows up to 60 s of startup
    readinessProbe:
      httpGet: { path: /readyz, port: 8000 }
      periodSeconds: 5
      timeoutSeconds: 2
      failureThreshold: 2
    livenessProbe:
      httpGet: { path: /livez, port: 8000 }
      periodSeconds: 10
      timeoutSeconds: 2
      failureThreshold: 3         # 30 s of no response before restart
```

- Liveness thresholds generous; readiness thresholds tight.
- Graceful shutdown: on SIGTERM, uvicorn stops accepting and drains; give it
  `terminationGracePeriodSeconds` > longest request. A `preStop` sleep of a few seconds lets
  the endpoint removal propagate before the process stops accepting connections.

## 4. Docker / Compose

```dockerfile
HEALTHCHECK --interval=10s --timeout=2s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/livez', timeout=2).status == 200 else 1)"]
```

Using the Python stdlib avoids installing `curl` into slim images. In Compose, gate dependent
services on health:

```yaml
services:
  db:
    image: postgres:17
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER}"]
      interval: 5s
      retries: 10
  api:
    depends_on:
      db: { condition: service_healthy }
```

## 5. Next.js / Node

App Router route handler:

```ts
// app/api/livez/route.ts
export const dynamic = "force-dynamic"; // never cache a health response

export function GET() {
  return Response.json({ status: "ok" });
}
```

Readiness for a Node service calls dependencies with `AbortSignal.timeout(1000)` and returns
503 on any failure, following the same rules as above.

## 6. Startup checks vs readiness

Fail fast at startup for things that will never fix themselves: missing env vars, invalid
config, unreachable migrations version. Crash with a clear CRITICAL log (the orchestrator shows
`CrashLoopBackOff`, which is the right signal). Readiness is for conditions that can recover
(DB temporarily down).

```python
# at import / lifespan start
settings = Settings()          # pydantic-settings: raises ValidationError listing every missing var
```

## 7. Testing

```python
def test_livez(client):
    assert client.get("/livez").json() == {"status": "ok"}

class DownEngine:
    """Fake engine whose connect() fails like an unreachable database."""
    def connect(self):
        raise ConnectionError("db down")

def test_readyz_reports_db_down(client, monkeypatch):
    monkeypatch.setattr(client.app.state, "engine", DownEngine())
    r = client.get("/readyz")
    assert r.status_code == 503
    assert r.json()["checks"]["database"]["ok"] is False
```

`client` must be created with `with TestClient(app) as client:` so the lifespan has populated
`app.state`. Prefer swapping a fake on `app.state` over patching library internals; see the
`testing` skill.

## Checklist

- [ ] Liveness has no external dependencies.
- [ ] Readiness checks only hard dependencies, concurrently, each with a <= 1 s timeout.
- [ ] Readiness returns 503 while draining on shutdown.
- [ ] Probes unauthenticated, untraced, not in OpenAPI, no internal details in the body.
- [ ] Startup failures for bad config crash the process instead of looping in readiness.

Sources:
- https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/
- https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/
- https://fastapi.tiangolo.com/advanced/events/
- https://docs.docker.com/reference/dockerfile/#healthcheck
- https://docs.docker.com/compose/how-tos/startup-order/
- https://www.uvicorn.org/deployment/
- https://nextjs.org/docs/app/api-reference/file-conventions/route
