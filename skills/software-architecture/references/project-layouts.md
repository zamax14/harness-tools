# Project layouts for Python and TypeScript services

Principles behind every layout below:
- `src/` layout for Python packages (tests import the installed package, not the working directory).
- Feature/context folders first; layers inside a feature only when the feature has real logic.
- One composition root (app factory / `main.ts`) where adapters are wired to the core.
- Tests mirror the source tree; unit tests for the core, a few integration tests per adapter.
- Grow the layout when pain appears; the small layout is not a "wrong" version of the large one.

## Python: small FastAPI service (CRUD, < ~5k LOC)

```
myapi/
  pyproject.toml          # uv project; ruff, pytest config
  uv.lock
  .env.example
  alembic.ini
  migrations/             # alembic (env.py, versions/)
  src/myapi/
    __init__.py
    main.py               # create_app(), lifespan, include routers
    settings.py           # pydantic-settings BaseSettings
    db.py                 # engine, sessionmaker, get_session dependency, Base
    todos/
      __init__.py
      models.py           # SQLAlchemy 2.0 Mapped[] models
      schemas.py          # pydantic v2 request/response models
      service.py          # functions taking Session + typed args
      routes.py           # APIRouter
    users/
      ...
  tests/
    conftest.py           # app/client/session fixtures (TestClient or httpx.AsyncClient + ASGITransport)
    todos/test_routes.py
    todos/test_service.py
```

## Python: service with real domain logic (hexagonal per context)

```
src/shop/
  main.py                 # composition root: builds adapters, passes them to routers
  settings.py
  shared/                 # tiny: base exceptions, Money, clock Protocol - resist growth
  orders/
    api.py                # PUBLIC: functions/DTOs other contexts may import
    domain/
      model.py            # entities, value objects, invariants (pure)
      events.py           # OrderSubmitted, ... (frozen dataclasses)
      ports.py            # Protocols: Orders, PaymentGateway
    application/
      use_cases.py        # submit_order(cmd, orders, gateway) -> ...
    adapters/
      sql/                # ORM rows, mappers, SqlOrders
      http/routes.py      # FastAPI router (driving adapter)
      payments_stripe.py  # driven adapter
  billing/
    ...
tests/
  orders/unit/            # domain + use cases with fakes, no I/O, fast
  orders/integration/     # SQL adapter against real Postgres (testcontainers)
  e2e/                    # a few HTTP-level tests
```

Rules for this layout:
- `domain/` imports only stdlib (+ pydantic if you choose it for value objects). Enforce with
  import-linter `forbidden` contract.
- Other contexts import only `orders.api`. Enforce with an `independence` contract (see
  `monolith-vs-microservices.md`).
- `shared/` is a smell magnet: anything added there must be used by 3+ contexts and be stable.

## Python: data / ML project

```
project/
  pyproject.toml
  data/                   # git-ignored; raw/, interim/, processed/ (or DVC/lakeFS)
  notebooks/              # exploration only; numbered, outputs stripped (nbstripout)
  src/project/
    io.py                 # load/save (parquet, duckdb, geopandas) - the imperative shell
    features.py           # pure DataFrame -> DataFrame transforms (pandas/polars)
    train.py              # torch training loop, config via dataclass/pydantic
    evaluate.py
    cli.py                # argparse/typer entry points: `uv run project train --config ...`
  configs/                # yaml/toml experiment configs
  tests/                  # transforms tested on tiny in-memory frames
```

Move logic out of notebooks into `src/` as soon as a second notebook needs it.

## Python: library / CLI tool

```
mytool/
  pyproject.toml          # [project.scripts] mytool = "mytool.cli:main"
  src/mytool/
    __init__.py           # public API re-exports, __all__
    core.py               # logic, no printing
    cli.py                # argparse, I/O, exit codes
    py.typed              # ship type hints
  tests/
```

## Python: uv workspace (several deployables, shared libs)

```
repo/
  pyproject.toml          # [tool.uv.workspace] members = ["packages/*", "services/*"]
  uv.lock                 # one lock for the workspace
  packages/core/          # shared domain lib (its own pyproject)
  services/api/           # depends on core = { workspace = true }
  services/worker/
```

## TypeScript: Next.js (App Router) app

```
web/
  package.json
  tsconfig.json           # strict, paths: { "@/*": ["./src/*"] }
  next.config.ts
  prisma/schema.prisma
  src/
    app/                  # routes only: layout.tsx, page.tsx, route.ts, loading/error
      (marketing)/...
      dashboard/
        page.tsx          # Server Component: calls features/* server functions
    features/
      invoices/
        components/       # feature UI (client components marked "use client")
        server/           # queries.ts / actions.ts ("use server"), Prisma access
        model.ts          # pure types + logic, Zod schemas
        index.ts          # public exports for other features
    components/ui/        # design-system primitives (no feature logic)
    lib/                  # db client singleton, auth, env.ts (Zod-validated)
  tests/ or co-located *.test.ts (Vitest), e2e/ (Playwright)
```

Rules: `app/` stays thin (routing, layout, data loading delegated to `features/*/server`); database and
secrets only in server-only modules (`import "server-only"`); Zod-validate every Server Action input.

## TypeScript: Vite SPA (React + TanStack Query)

```
src/
  main.tsx                # QueryClientProvider, router
  routes/                 # page components (TanStack Router or React Router)
  features/<name>/{api.ts, hooks.ts, components/, model.ts}
  components/ui/
  lib/{http.ts, env.ts}
```

`api.ts` holds typed fetchers (validated with Zod); `hooks.ts` wraps them in `useQuery`/`useMutation`
with query-key factories; components never call `fetch` directly.

## TypeScript: Node API service

```
src/
  main.ts                 # composition root: env, db, server, graceful shutdown
  http/server.ts          # Fastify/Hono/Express app factory
  modules/<context>/{routes.ts, service.ts, domain.ts, repo.ts, index.ts}
  lib/{env.ts, logger.ts}
```

## TypeScript monorepo (pnpm workspaces)

```
pnpm-workspace.yaml       # packages: ["apps/*", "packages/*"]
apps/web, apps/api
packages/schemas          # shared Zod schemas -> types for web and api
packages/ui
turbo.json                # optional task caching
```

Share schemas/types, not runtime business logic, between frontend and backend unless it is truly
identical (validation rules are the classic legitimate case).

## Anti-patterns

| Layout smell | Why it hurts | Fix |
|---|---|---|
| Top-level `models/ services/ controllers/ utils/` for a big app | Every feature touches every folder | Feature folders |
| `common/` or `shared/` bigger than any feature | Hidden coupling hub | Move code to its owner |
| Interfaces in `interfaces/`, implementations in `impl/` | Ports far from their consumers | Ports next to the domain that owns them |
| Deep nesting (`src/app/core/domain/model/entities/user/`) | Navigation cost | <= 3-4 levels |
| Tests in a separate repo | Drift | Same repo, mirrored tree |

Sources:
- https://docs.astral.sh/uv/concepts/projects/layout/
- https://docs.astral.sh/uv/concepts/projects/workspaces/
- https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/
- https://fastapi.tiangolo.com/tutorial/bigger-applications/
- https://nextjs.org/docs/app/getting-started/project-structure
- https://tanstack.com/query/latest/docs/framework/react/overview
- https://pnpm.io/workspaces
- https://import-linter.readthedocs.io/
