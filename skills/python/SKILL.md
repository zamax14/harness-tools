---
description: Modern Python 3.12+ practice - uv projects, ruff, strict typing (PEP 695, Protocol, TypedDict), dataclasses vs pydantic, asyncio/TaskGroup, concurrency choice, idioms, packaging, profiling. Use when writing, reviewing, setting up or refactoring any Python code, pyproject.toml, or Python tooling.
---

# Python (3.12+, current 3.14/3.15)

## Core rules

- Manage every project with uv: `uv init --package`, `uv add`, `uv run`, commit `uv.lock`. Never
  `pip install` into a project or hand-edit pinned versions - the lockfile is the source of truth.
- Use the src layout (`src/<pkg>/`) for anything importable; tests import the installed package,
  not the working directory.
- Lint and format with ruff. Keep ruff's default rule set (>= 0.16, ~400 rules) and add to it with
  `extend-select`; never replace it with a short `select` list. Pin ruff exactly in the dev group.
- Type-check in strict mode (pyright default, mypy when you need its plugins). New code is fully
  annotated; `Any` and `# type: ignore` need a code and a reason.
- Use modern syntax: `list[int]`, `X | None`, `type Alias = ...`, `def f[T](x: T) -> T`,
  `class Box[T]:`. Never `typing.List`, `Optional`, `TypeVar` boilerplate on 3.12+.
- Model data at boundaries with pydantic, inside the program with `@dataclass(frozen=True, slots=True)`.
  Never pass raw `dict[str, Any]` through more than one function.
- Use `pathlib.Path`, `with` for every resource, `datetime.now(UTC)` (never naive datetimes),
  `open(..., encoding="utf-8")` explicitly.
- Never use mutable default arguments, bare `except:`, `except Exception: pass`, or
  `from module import *`. Catch the narrowest exception and either handle, re-raise, or add
  context with `raise NewError(...) from exc`.
- In async code use `asyncio.TaskGroup` and `asyncio.timeout()`; never fire-and-forget
  `create_task` without keeping a reference; never call blocking I/O inside `async def`.
- Measure before optimizing: profile (`py-spy`, `python -m profiling.sampling` on 3.15,
  `cProfile`), then fix the hot spot. No speculative micro-optimizations.
- Use `logging` (module-level `logger = logging.getLogger(__name__)`), never `print` in library
  code; pass args lazily: `logger.info("user %s", uid)`.

## Decisions

| Need | Default | Deviate when |
|------|---------|--------------|
| Internal record | `@dataclass(frozen=True, slots=True)` | need validation/coercion -> pydantic; need converters/validators without pydantic -> attrs |
| External input (HTTP, JSON, env, files) | pydantic v2 `BaseModel` / `TypeAdapter` | hot path with trusted data -> dataclass + msgspec |
| Shape of a dict you don't own (JSON, kwargs) | `TypedDict` | you own it -> dataclass |
| Structural interface | `Protocol` | you need shared implementation -> ABC |
| Fixed set of values | `enum.StrEnum` / `Literal[...]` | values only used in type hints -> `Literal` |
| Type checker | pyright strict | Django/pydantic plugins required -> mypy strict; ty is still beta |
| I/O-bound concurrency | asyncio (anyio in libraries) | sync codebase, few calls -> `ThreadPoolExecutor` |
| CPU-bound parallelism | `ProcessPoolExecutor` | numpy/polars release the GIL -> threads; 3.14t free-threaded build -> threads |
| Build backend | `uv_build` | build hooks, VCS versions -> hatchling |
| Script with deps | PEP 723 inline metadata + `uv run script.py` | grows past one file -> package |
| Task runner | `[project.scripts]` + `uv run` | many shell steps -> a `justfile`/Makefile |

## Workflow for a new project

```bash
uv init --package acme && cd acme       # src layout, uv_build backend, .python-version
uv python pin 3.14
uv add httpx pydantic
uv add --dev ruff pyright pytest pytest-cov
uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest
```

CI: `uv sync --locked` (fails if the lock is stale), then the same four commands.

## References

- `${CLAUDE_SKILL_DIR}/references/project-setup.md` - read when creating or restructuring a project:
  uv commands, pyproject fields, dependency groups vs extras, lockfile, scripts, PEP 723, packaging and publishing.
- `${CLAUDE_SKILL_DIR}/references/tooling.md` - read when configuring ruff, pyright/mypy strict,
  pytest, pre-commit or CI for a Python repo.
- `${CLAUDE_SKILL_DIR}/references/typing.md` - read when writing non-trivial annotations: PEP 695
  generics, Protocol, TypedDict, Literal, Self, overload, ParamSpec, TypeGuard/TypeIs, narrowing.
- `${CLAUDE_SKILL_DIR}/references/data-modeling.md` - read when choosing between dataclasses,
  pydantic, attrs, TypedDict, NamedTuple, enums.
- `${CLAUDE_SKILL_DIR}/references/idioms.md` - read when writing or reviewing everyday code:
  pathlib, context managers, generators/itertools, functools, exceptions, logging, anti-patterns.
- `${CLAUDE_SKILL_DIR}/references/async-concurrency.md` - read for asyncio, TaskGroup, timeouts,
  cancellation, anyio, and choosing threads vs processes vs async.
- `${CLAUDE_SKILL_DIR}/references/performance.md` - read when something is slow: profiling
  workflow, data-structure choices, caching, vectorization, when to reach for native code.
- `${CLAUDE_SKILL_DIR}/examples/pyproject.toml` - copy as the starting pyproject for a new project.

## Related skills

- `fastapi` - web APIs with FastAPI, Pydantic v2, SQLAlchemy async.
- `databases` - SQL modeling, indexes, transactions, SQLAlchemy loading, alembic migrations.
