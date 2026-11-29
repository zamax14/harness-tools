---
description: Test strategy and practice for Python (pytest, Hypothesis, FastAPI, SQLAlchemy, testcontainers) and TS (Vitest, Testing Library, Playwright, fast-check). Use when writing, reviewing or fixing tests, doing TDD, fixing a bug (regression test), testing an API or DB, choosing mocks or fakes, or chasing flaky tests.
---

# Testing

Goal: tests that fail when behaviour breaks and survive refactors. Defaults: pytest 9 +
pytest-cov (branch) + Hypothesis for Python; Vitest 5 + Testing Library + MSW + Playwright for TS.

## Core rules

- **Bug fix = failing test first.** Reproduce the bug as a test, watch it fail for the right
  reason, then fix. Every fixed bug leaves a regression test.
- **Test behaviour at a public seam** (return value, raised error, HTTP response, rendered
  output, rows written). Never assert on private helpers, internal call counts or component
  state - those tests break on refactor and catch nothing.
- **Name = condition + expectation**: `test_withdraw_more_than_balance_raises`, not `test_withdraw`.
- **Arrange / Act / Assert, one act per test.** No `if`/loops in tests; expected values are
  literals. Many inputs -> `@pytest.mark.parametrize` / `it.each`.
- **Mock only at process boundaries** (network, clock, randomness, third-party APIs, LLM
  providers). Run your own code and your database for real. Prefer fakes (in-memory repo,
  `FixedClock`, `GenericFakeChatModel`) over `Mock()`; when mocking, always `autospec=True`.
- **Intercept HTTP at the transport** (`httpx.MockTransport`, respx, MSW with
  `onUnhandledRequest: "error"`), never by patching `client.get`.
- **Real Postgres, not SQLite** for DB tests: testcontainers (or CI service), migrated with
  alembic, each test in a rolled-back transaction (`join_transaction_mode="create_savepoint"`).
- **FastAPI**: build the app from a factory, swap deps with `app.dependency_overrides`, clear
  them in teardown; `with TestClient(app)` when there is a lifespan.
- **No sleeps, no real clock, no unseeded randomness, no shared mutable state.** Wait on
  conditions (`findBy*`, web-first assertions, awaited tasks). Tests must pass in random order.
- **Fix flaky tests within a day or quarantine with an issue link.** Retries only for E2E.
- **Coverage = branch coverage as a ratchet**, never a vanity target.
- **Strict config**: pytest `strict = true` + `filterwarnings = ["error"]`; ruff `PT` rules.
- Commands: `uv run pytest -x --lf -q`, `uv run pytest -n auto --cov`, `npx vitest`,
  `npx playwright test --ui`.

## Decisions

| Question | Default | Deviate when |
|---|---|---|
| Shape | Library/data code: pyramid (unit-heavy). Web API/UI: trophy (integration-heavy) | - |
| Async Python tests | anyio plugin `@pytest.mark.anyio` (FastAPI stack) | Pure-asyncio lib already on pytest-asyncio >= 1.0 (`loop_scope=`) |
| API test client | `TestClient` (sync tests) | Async fixtures/sessions shared with app -> `httpx.AsyncClient(transport=ASGITransport(app=app))` |
| DB isolation | Transaction rollback per test | Code opens its own connections / needs real commits -> TRUNCATE after test |
| Double | Fake | Need to verify an outgoing call to a boundary -> autospec spy |
| Many cases | `parametrize` (known up front) | Cases discovered at runtime -> `subtests` (pytest >= 9) |
| "For all inputs" rules, parsers, round-trips | Hypothesis / fast-check | - |
| Component DOM | Vitest + jsdom + Testing Library | Layout/CSS/observers matter -> Vitest Browser Mode (Playwright provider) |
| Critical journeys, async RSC, auth flows | Playwright, few tests | - |
| Snapshot | Inline literal assert | Large stable artefact (OpenAPI, SQL, emails) -> inline-snapshot / syrupy / `toMatchFileSnapshot` |
| Time | Inject a `Clock` | Legacy code -> `time-machine`; TS -> `vi.useFakeTimers()` + `vi.setSystemTime()` |

## Version notes (verify before relying on older docs)

- pytest 9: native `[tool.pytest]` TOML table, `strict` option, built-in `subtests`, Python >= 3.10.
- pytest-asyncio 1.0 removed the `event_loop` fixture; use `loop_scope`.
- Vitest 5: Node >= 22, mocks cleared before each test by default, unawaited assertions fail,
  no parent-dir config lookup, `workspace` gone (use `projects`).
- Starlette TestClient warns unless `httpx2` is installed in the dev group.

## References

- `${CLAUDE_SKILL_DIR}/references/strategy-and-tdd.md` - deciding what/how much to test, TDD loop, naming, AAA, regression-test workflow, test review checklist.
- `${CLAUDE_SKILL_DIR}/references/pytest-core.md` - pytest config, layout and conftest, fixtures, parametrize, subtests, tmp_path, monkeypatch, caplog, markers, xdist.
- `${CLAUDE_SKILL_DIR}/references/pytest-async-and-coverage.md` - async tests (anyio vs pytest-asyncio, loop scopes, lifespan) and coverage config (Python and Vitest).
- `${CLAUDE_SKILL_DIR}/references/test-doubles.md` - choosing stub/fake/spy/mock, DI with Protocols, fake LLMs, HTTP mocking (MockTransport, respx, MSW), mock smells.
- `${CLAUDE_SKILL_DIR}/references/property-based.md` - Hypothesis and fast-check: property patterns, strategies, stateful tests, profiles, replaying failures.
- `${CLAUDE_SKILL_DIR}/references/fastapi-and-databases.md` - FastAPI clients, dependency overrides, testcontainers Postgres, rollback isolation (sync/async), factories, migrations, DataFrame asserts.
- `${CLAUDE_SKILL_DIR}/references/typescript-vitest-playwright.md` - Vitest config and v5 changes, Testing Library queries and user-event, TanStack Query wrappers, Browser Mode, Playwright E2E and auth setup, zod tests.
- `${CLAUDE_SKILL_DIR}/references/flaky-and-snapshots.md` - flaky-test causes, diagnosis commands and policy; when and how to use snapshots.
- `${CLAUDE_SKILL_DIR}/examples/test_fastapi_db_example.py` - runnable single-file FastAPI + SQLAlchemy + testcontainers rollback template (needs Docker).
- `${CLAUDE_SKILL_DIR}/examples/vitest.config.ts` - Vitest 5 config with node/jsdom projects and coverage.

## Related skills

- `errors-and-observability` - what error shapes and logs to assert on (problem details, caplog/structlog capture).
- `secure-coding` - security test cases (authz/IDOR, injection, SSRF) to add to the suite.
