# The Twelve-Factor App, applied

The methodology (Heroku, 2011; open-sourced in 2024 for community updates) for services that deploy
cleanly to any platform. Each factor below: the rule, how to apply it in Python/TS services, and the
anti-pattern.

## I. Codebase - one codebase tracked in VCS, many deploys

- One repo (or one directory in a monorepo) per deployable app; staging/prod are deploys of the same code
  at different commits.
- Shared code between apps = a library with its own version, not copy-paste.
- Anti-pattern: a `prod` branch with hand-applied hotfixes diverging from `main`.

## II. Dependencies - explicitly declare and isolate

- Python: `pyproject.toml` + `uv.lock` committed; `uv sync --locked` in CI and Docker. TS: `package.json`
  + lockfile; `npm ci` / `pnpm install --frozen-lockfile`.
- Never rely on system packages being present; if you need a binary (ffmpeg, gdal), install it in the
  Dockerfile.
- Anti-pattern: `pip install` in a README without versions; global `npm i -g` tools required to build.

## III. Config - store config in the environment

Config = everything that varies between deploys (URLs, credentials, feature toggles per env). Code and
non-varying settings (routes, constants) stay in code.

```python
# settings.py - pydantic-settings v2
from pydantic import PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="APP_", env_file=".env", extra="ignore")
    database_url: PostgresDsn
    api_key: SecretStr
    log_level: str = "INFO"

settings = Settings()   # fails at startup if required vars are missing
```

```ts
// env.ts - Zod 4
import { z } from "zod";
export const env = z.object({
  DATABASE_URL: z.url(),
  PORT: z.coerce.number().int().default(3000),
  NODE_ENV: z.enum(["development", "test", "production"]).default("development"),
}).parse(process.env);
```

- Test: could you open-source the repo right now without leaking credentials?
- `.env` for local dev only, git-ignored; commit `.env.example` with every key and no secrets.
- No `config/production.py` vs `config/staging.py` "environments" in code - they multiply.
- Secrets in production come from the platform's secret store injected as env or mounted files.

## IV. Backing services - treat as attached resources

- DB, cache, queue, SMTP, object storage are addressed by URL/credentials from config; swapping a local
  Postgres for a managed one is a config change, not a code change.
- Anti-pattern: hardcoded `localhost:5432`, or code paths like `if ENV == "prod": use_s3()`.

## V. Build, release, run - strictly separate stages

- Build: produce an immutable artifact (Docker image tagged with the git SHA, wheel, static bundle).
- Release: artifact + config for an environment, with a unique release ID.
- Run: start processes from a release. Never edit code on a running server.
- DB migrations (alembic `upgrade head`, `prisma migrate deploy`) run as a release step or one-off
  process, not at import time of every worker.

## VI. Processes - stateless, share-nothing

- No in-memory sessions, no local file uploads expected to persist, no sticky sessions. State goes to a
  backing service (Postgres, Redis, S3).
- In-process caches are fine only as caches (safe to lose).
- Anti-pattern: writing uploads to `./uploads` on one container; background threads holding job state.

## VII. Port binding - export services via port binding

- The app is self-contained and listens on a port from config: `uvicorn app.main:app --host 0.0.0.0
  --port "$PORT"`, `fastapi run --port "$PORT"`, Node `server.listen(env.PORT)`.
- No dependence on an injected web server (e.g. deploying into a shared Apache).

## VIII. Concurrency - scale out via the process model

- Scale by running more processes/containers of each type (web, worker, scheduler), not by bigger
  threads-in-one-process designs.
- Separate process types in the same codebase: `web` (uvicorn), `worker` (arq/Celery/Dramatiq, BullMQ).
- Don't daemonize or write PID files; the platform (systemd, Docker, Kubernetes) manages processes.

## IX. Disposability - fast startup, graceful shutdown

- Start in seconds. Stop gracefully on SIGTERM: stop accepting, finish in-flight requests, close pools.
- Workers: return unfinished jobs to the queue (make jobs idempotent and re-entrant).

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(timeout=10)
    yield                                  # uvicorn handles SIGTERM, then this cleanup runs
    await app.state.http.aclose()
    await engine.dispose()

app = FastAPI(lifespan=lifespan)
```

```ts
const server = app.listen(env.PORT);
process.on("SIGTERM", () => {
  server.close(() => process.exit(0));      // stop accepting, finish in-flight
  setTimeout(() => process.exit(1), 10_000).unref();   // hard deadline
});
```

Docker: use exec-form `CMD ["uvicorn", ...]` so the app is PID 1 and receives SIGTERM directly (shell
form `CMD uvicorn ...` wraps it in `/bin/sh -c`, which does not forward signals). Use `--init` or
`tini` if the process spawns children.

## X. Dev/prod parity - keep environments similar

- Same backing services in dev as prod (Postgres in Docker Compose, not SQLite locally and Postgres in
  prod). Same major versions.
- Deploy often (hours, not weeks); the people who write code deploy it.
- Testcontainers (`testcontainers-python`, `@testcontainers/postgresql`) for integration tests against
  real services.

## XI. Logs - treat logs as event streams

- Write logs unbuffered to stdout (or stderr), one event per line; let the platform collect/route them.
- Structured JSON in production (`structlog`, `python-json-logger`; `pino` in Node), human format in dev.
- Never write log files or rotate them from the app.
- Python in Docker: set `PYTHONUNBUFFERED=1` so logs appear immediately.

## XII. Admin processes - run one-off tasks as processes

- Migrations, backfills, REPL sessions run as one-off processes from the *same release* and config:
  `docker compose run --rm app alembic upgrade head`, `kubectl exec`, `uv run python -m app.scripts.backfill`.
- Admin scripts live in the repo, versioned with the app - not in someone's home directory.

## Beyond the original twelve (commonly added)

- Health endpoints: `/healthz` (liveness, no dependencies) and `/readyz` (readiness, checks DB) for
  orchestrators.
- Telemetry: metrics + traces via OpenTelemetry, alongside logs.
- Security: secrets from a manager, least-privilege credentials per service, dependency scanning.
- API-first: contracts (OpenAPI) defined and versioned.

## Checklist

- [ ] All per-env config via env vars, validated at startup; `.env.example` committed
- [ ] Lockfile committed; reproducible install in CI and Docker
- [ ] Image tagged with git SHA; no code edits on servers
- [ ] No local state that must survive a restart
- [ ] Listens on `$PORT`; SIGTERM handled within the platform's grace period
- [ ] Logs to stdout, structured in prod
- [ ] Migrations and admin tasks as one-off processes from the same release

Sources:
- https://12factor.net/
- https://github.com/twelve-factor/twelve-factor
- https://docs.pydantic.dev/latest/concepts/pydantic_settings/
- https://fastapi.tiangolo.com/advanced/events/
- https://docs.docker.com/reference/dockerfile/#cmd
- https://docs.astral.sh/uv/guides/integration/docker/
- https://testcontainers.com/
