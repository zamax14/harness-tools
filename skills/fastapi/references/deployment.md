# Deployment

Default: Docker image built with uv (multi-stage, locked deps, non-root), running
`fastapi run` (uvicorn) as a single process per container, scaled by replicas. Migrations run
as a separate step before rollout. A complete Dockerfile is in `examples/Dockerfile`.

## Process model

| Platform | Run | Why |
|---|---|---|
| Kubernetes, ECS, Cloud Run, Fly, Nomad | 1 uvicorn process per container, replicas for scale | orchestrator restarts and balances; extra in-container workers hide crashes and double memory per pod |
| Single VM / docker compose without replicas | `fastapi run --workers N` (N ~ CPU cores) | uvicorn supervises and restarts workers itself |
| Legacy gunicorn setups | `gunicorn -k uvicorn_worker.UvicornWorker` (package `uvicorn-worker`) | only if you need gunicorn features; `uvicorn.workers` is deprecated |

The old `tiangolo/uvicorn-gunicorn-fastapi` image is deprecated; build your own.

`fastapi run` == uvicorn with production defaults (no reload, host 0.0.0.0). `fastapi dev` ==
reload + 127.0.0.1, development only. Both read `[tool.fastapi] entrypoint` from
`pyproject.toml`; in an image without that file pass `--entrypoint app.main:app`.

## Dockerfile (uv, multi-stage)

```dockerfile
# syntax=docker/dockerfile:1
FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1 UV_PYTHON_DOWNLOADS=0
WORKDIR /app
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-editable
COPY . /app
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-editable

FROM python:3.13-slim
RUN groupadd --system app && useradd --system --gid app --no-create-home app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
CMD ["fastapi", "run", "--entrypoint", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
```

Why each piece:
- Pin the uv image tag (`0.13.10`), not `latest`: reproducible builds.
- Dependencies install before `COPY . /app`, so code edits do not reinstall packages.
- `--locked`: fail if `uv.lock` is out of date instead of silently resolving new versions.
- `--no-editable`: the project is installed into `.venv` as a normal package, so the final stage
  needs only `.venv`, not the source tree.
- `UV_COMPILE_BYTECODE=1`: faster cold start (no `.pyc` compilation at first import).
- `UV_LINK_MODE=copy`: required with cache mounts (different filesystems, no hardlinks).
- `UV_NO_DEV=1`: dev group (pytest, ruff) stays out of the image.
- `UV_PYTHON_DOWNLOADS=0`: use the base image's Python in both stages so the venv paths match.
- Same Python base image in both stages; a mismatch breaks the venv's interpreter symlink.
- Exec-form `CMD` (JSON array): the server is PID 1 and receives SIGTERM for graceful shutdown.
- Non-root user; no compilers or uv in the final image.
- `.dockerignore`: `.venv`, `.git`, `__pycache__`, `.env`, `tests` - keeps secrets and junk out.

Native deps that need compilers (rare with wheels): install `build-essential` only in the
builder stage.

## Proxies and HTTPS

- Terminate TLS at the load balancer / ingress. Pass `--proxy-headers` so `request.url` and
  client IP reflect `X-Forwarded-*`.
- uvicorn trusts forwarded headers only from `--forwarded-allow-ips` (default `127.0.0.1`).
  In containers behind a proxy on another IP, set it to the proxy's IPs / CIDR; `"*"` only
  when the container is unreachable except through the proxy.
- Serving under a path prefix (`/api`): `fastapi run --root-path /api` (the `FastAPI(root_path=)`
  parameter is deprecated since 0.146).

## Health checks

```python
@app.get("/healthz", include_in_schema=False)       # liveness: process is up, no dependencies
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)        # readiness: can serve traffic
async def readyz(session: SessionDep) -> dict[str, str]:
    await session.execute(text("SELECT 1"))
    return {"status": "ready"}
```

- Liveness must not check the DB: a DB outage would restart every pod and make it worse.
- Docker `HEALTHCHECK` with `python -c "urllib.request.urlopen(...)"` avoids installing curl.

## Migrations

- Run `alembic upgrade head` as a pre-deploy job / init container / release command, once per
  deploy. Never in app lifespan with multiple workers or replicas (they race).
- Migrations must be backward compatible with the currently running code (expand/contract); see
  the `databases` skill.

## Configuration and secrets

- All config via env vars read by `Settings` (prefix `APP_`). Secrets from the platform's secret
  store (env or `secrets_dir` files), never baked into the image or `.env` in the image.
- `debug=False`, docs disabled or protected for private APIs.
- Logging: JSON logs to stdout; configure uvicorn's log config or use `--log-config`.
  Include a request id (middleware or `X-Request-ID` from the proxy).

## Graceful shutdown

- uvicorn on SIGTERM stops accepting connections, waits for in-flight requests
  (`--timeout-graceful-shutdown N` caps it), then runs lifespan shutdown (pool dispose).
- Set the orchestrator's termination grace period longer than that timeout.
- `BackgroundTasks` still pending at shutdown may be lost; use a queue for durable work.

## Sizing

- Async workers: one process handles many concurrent I/O-bound requests. Scale processes by CPU,
  not by expected concurrency.
- DB connections = replicas x workers x (pool_size + max_overflow). Keep under the server limit,
  or use PgBouncer. `Depends(get_session, max_concurrency=N)` can cap sessions per process.
- Memory: each worker imports the whole app; ML models loaded in lifespan multiply by workers.

## Observability

- `fastapi[standard]` includes the OpenTelemetry SDK; exporter auto-configuration from `OTEL_*`
  env vars is opt-in since 0.143 (`FASTAPI_OTEL_AUTO_CONFIGURE=true` or
  `FastAPI(telemetry={"auto_configure": True})`).
- Expose metrics (Prometheus) or traces; log unhandled exceptions once in the `Exception` handler.

## Checklist

- [ ] Multi-stage uv build, pinned uv tag, `--locked`, dev deps excluded, non-root user.
- [ ] Exec-form `CMD` with `fastapi run` (or uvicorn); one process per container on orchestrators.
- [ ] `--proxy-headers` and `--forwarded-allow-ips` set for the actual proxy.
- [ ] Liveness without DB, readiness with DB.
- [ ] Migrations as a separate step; backward compatible.
- [ ] Secrets from the environment, not the image.

Sources:
- https://fastapi.tiangolo.com/deployment/docker/
- https://fastapi.tiangolo.com/deployment/server-workers/
- https://fastapi.tiangolo.com/advanced/behind-a-proxy/
- https://fastapi.tiangolo.com/fastapi-cli/
- https://fastapi.tiangolo.com/advanced/opentelemetry/
- https://docs.astral.sh/uv/guides/integration/docker/
- https://www.uvicorn.org/deployment/
- https://www.uvicorn.org/settings/
