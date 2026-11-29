# Flaky tests and snapshot tests

## Part A. Flaky tests

A flaky test passes and fails on the same code. Treat it as a bug in the test or the code,
never as noise: it trains the team to ignore red CI.

### 1. Causes and fixes

| Cause | Symptom | Fix |
|---|---|---|
| Real time (`now()`, `Date.now()`) | Fails near midnight, month end, DST, on slow runners | Inject a clock; `time-machine`; `vi.setSystemTime` |
| Sleeps as synchronisation | Passes locally, fails on loaded CI | Wait on a condition: `findBy*`, web-first assertions, `await task`, events |
| Order dependence / shared state | Fails only in full run or with xdist | Function-scoped fixtures; reset singletons; replay the printed `--randomly-seed` to reproduce |
| Unseeded randomness | Fails once in N runs | Seed (`random.Random(0)`, `np.random.default_rng(0)`, `torch.manual_seed(0)`); pytest-randomly prints the seed |
| Real network / third-party API | Timeouts, rate limits | Transport-level mock (`httpx.MockTransport`, MSW, `page.route`) |
| Port / file collisions in parallel runs | `Address in use`, partial files | Port 0 (OS-assigned), `tmp_path`, per-worker DB names |
| Unordered collections | Fails with different hash seed | Compare sets, sort before comparing, `check_row_order=False` |
| Float nondeterminism (GPU, parallel reductions, BLAS threads) | Last-digit differences | `pytest.approx` / `assert_allclose` with tolerances; `torch.use_deterministic_algorithms(True)` |
| Async races | Intermittent "different loop", missing rows | Await everything you start; align loop scopes; use timeouts to surface hangs |
| Timezone / locale of the runner | Fails only on CI or another dev's machine | Set `TZ=UTC` and locale in CI; test explicit zones |
| Test pollution through env vars / cwd | Later tests see changed env | `monkeypatch`, `vi.stubEnv` + `unstubEnvs` |
| Leaked mocks/overrides | Unrelated test sees fake behaviour | `dependency_overrides.clear()` in teardown, `restoreMocks: true` |
| E2E selectors on unstable DOM | Element not found / detached | Role locators, auto-waiting assertions, avoid `nth()` on dynamic lists |
| Resource exhaustion | Fails late in the run | Close sessions, dispose engines, close browsers in teardown |

### 2. Diagnose

```bash
# Reproduce by repetition (pytest-repeat) and random order
uv run pytest tests/test_x.py::test_y --count=200 -x
uv run pytest --randomly-seed=12345                       # replay a failing order (pytest-randomly)
uv run pytest -n 8 tests/                                 # expose parallel collisions

# Find the polluting test: bisect the order (pytest-randomly prints the seed;
# detect-test-pollution automates the bisect)
uv run detect-test-pollution --failing-test tests/test_y.py::test_y --tests tests/

# Vitest / Playwright
npx vitest run --sequence.shuffle.tests --repeats=50 src/foo.test.ts
npx playwright test e2e/checkout.spec.ts --repeat-each=30 --workers=4
```

### 3. Policy

1. A flaky test gets fixed or quarantined within a day. Quarantine = marked
   (`@pytest.mark.flaky_quarantine` registered marker, deselected in the main job, run in a
   non-blocking job) **with an issue link in the reason**.
2. Retries (`pytest-rerunfailures --reruns 2`, Playwright `retries: 2`) are a CI-level safety net
   for E2E only, and every retry-pass must be visible in the report (Playwright marks them
   "flaky"). Never add retries to unit tests: they hide real races in your code.
3. The fix removes the nondeterminism. Increasing a timeout or a sleep is not a fix.

```python
# Bad: wait-and-hope
def test_worker_processes_job(queue):
    queue.put(job)
    time.sleep(2)
    assert store.get(job.id).status == "done"

# Good: wait on the condition with a deadline
def wait_until(pred, timeout=5.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(interval)
    raise AssertionError("condition not met within timeout")

def test_worker_processes_job(queue):
    queue.put(job)
    wait_until(lambda: store.get(job.id).status == "done")
```

Better still: run the worker synchronously in the test (`worker.process_one()`), so there is
nothing to wait for.

## Part B. Snapshot tests

A snapshot stores serialized output and fails when it changes. Cheap to write, easy to abuse.

### 4. When snapshots fit

Good fits:

- Large, stable, deterministic output that a human reviews as a whole: OpenAPI schema,
  generated SQL, CLI `--help`, rendered emails, error-message catalogues, serialized config.
- Characterization tests before refactoring legacy code (pin current behaviour, then refactor).
- Visual regression of key screens (Playwright `toHaveScreenshot`, Vitest browser
  `toMatchScreenshot`), on a fixed browser/OS image in CI.

Bad fits:

- Small values: assert them inline with a literal; the reviewer sees intent.
- Whole React component trees (`toMatchSnapshot()` of rendered HTML): breaks on every markup
  change, reviewers rubber-stamp `-u`. Assert user-visible behaviour with Testing Library instead.
- Output with timestamps, UUIDs, ordering noise, absolute paths: either normalize first or don't
  snapshot.

### 5. Python: inline-snapshot or syrupy

```python
# inline-snapshot: value lives in the test file; review in the diff
from inline_snapshot import snapshot

def test_problem_detail_for_missing_user(client):
    resp = client.get("/users/999")
    assert resp.json() == snapshot({
        "type": "https://api.example.com/problems/not-found",
        "title": "Not Found",
        "status": 404,
        "detail": "User 999 does not exist",
    })
```

```bash
uv run pytest --inline-snapshot=create    # fill empty snapshot() calls
uv run pytest --inline-snapshot=fix       # update changed values (review the diff!)
```

```python
# syrupy: external .ambr files, good for large outputs
def test_openapi_schema_is_stable(client, snapshot):
    assert client.get("/openapi.json").json() == snapshot
```

```bash
uv run pytest --snapshot-update           # writes tests/__snapshots__/*.ambr
```

Default: **inline-snapshot** for structured values up to a screenful; **syrupy** for large
artefacts (OpenAPI, generated files).

### 6. TypeScript

```ts
it("renders the invoice email", () => {
  expect(renderInvoiceEmail(invoice)).toMatchInlineSnapshot();   // filled on first run
});

it("matches the generated SQL", async () => {
  await expect(buildQuery(filters)).toMatchFileSnapshot("./__snapshots__/query.sql");
});
```

```bash
npx vitest run -u          # update snapshots
npx playwright test --update-snapshots
```

### 7. Snapshot rules

- **Deterministic input**: fixed clock, fixed seeds, sorted keys. Normalize volatile fields
  before snapshotting (`{**data, "id": "<id>", "created_at": "<ts>"}`), or use matchers
  (`expect.any(String)` in Vitest property matchers; syrupy `path_type` matchers).
- **Review snapshot diffs like code.** An update in a PR must be explained by the change.
- Never run `-u` / `--snapshot-update` to make CI green without reading the diff.
- CI must fail on missing or obsolete snapshots: under `CI=true` Vitest does not write new
  snapshots; syrupy fails on unused snapshots by default (do not add `--snapshot-warn-unused`);
  exclude volatile fields with `snapshot(exclude=props("id"))` or `paths("meta.created_at")`.
- Visual snapshots only in a pinned container image (fonts and antialiasing differ per OS).

Sources:
- https://docs.pytest.org/en/stable/explanation/flaky.html
- https://github.com/pytest-dev/pytest-rerunfailures
- https://github.com/pytest-dev/pytest-repeat
- https://github.com/asottile/detect-test-pollution
- https://playwright.dev/docs/test-retries
- https://playwright.dev/docs/test-snapshots
- https://15r10nk.github.io/inline-snapshot/latest/
- https://syrupy-project.github.io/syrupy/
- https://vitest.dev/guide/snapshot
