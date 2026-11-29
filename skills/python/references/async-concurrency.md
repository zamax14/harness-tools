# asyncio, anyio and choosing a concurrency model

## Which model

| Workload | Use | Why |
|----------|-----|-----|
| Many concurrent network/DB calls (I/O-bound) | asyncio (apps) / anyio (libraries) | thousands of cheap tasks, one thread |
| A few blocking calls in sync code | `concurrent.futures.ThreadPoolExecutor` | no async rewrite needed |
| Blocking library inside async code | `asyncio.to_thread(fn, ...)` / `anyio.to_thread.run_sync` | keeps the event loop responsive |
| CPU-bound pure Python | `ProcessPoolExecutor` | sidesteps the GIL; pay pickling cost |
| CPU-bound in numpy/polars/torch/duckdb | threads, or just let the library parallelize | they release the GIL internally |
| CPU-bound, free-threaded build (3.14t, PEP 779 supported) | threads | no GIL; verify your C extensions support it |
| Isolated CPU work without process overhead | `InterpreterPoolExecutor` (3.14+) | subinterpreters; only shareable/pickleable data crosses |
| Durable background jobs, retries, scheduling | a queue (Celery, arq, Dramatiq, RQ, cloud queue) | survives restarts; asyncio tasks do not |

Never mix models casually: one async event loop per thread, and no `asyncio.run()` inside
already-running async code (frameworks like FastAPI own the loop).

## asyncio essentials

```python
import asyncio

import httpx


async def fetch(client: httpx.AsyncClient, url: str) -> int:
    resp = await client.get(url)
    resp.raise_for_status()
    return len(resp.content)


async def main(urls: list[str]) -> list[int]:
    async with httpx.AsyncClient(timeout=10) as client:            # one client, connection pool
        async with asyncio.TaskGroup() as tg:                       # structured concurrency (3.11+)
            tasks = [tg.create_task(fetch(client, u)) for u in urls]
    return [t.result() for t in tasks]                              # all done here


if __name__ == "__main__":
    print(asyncio.run(main(["https://example.org"] * 3)))
```

`TaskGroup` semantics: if any task raises, the others are cancelled, and the errors are raised
together as an `ExceptionGroup` when the block exits. Nothing leaks.

```python
try:
    async with asyncio.TaskGroup() as tg:
        tg.create_task(a())
        tg.create_task(b())
except* httpx.HTTPStatusError as eg:
    for exc in eg.exceptions:
        logger.warning("upstream failed: %s", exc)
except* TimeoutError:
    logger.warning("timed out")
```

### TaskGroup vs gather

| | `TaskGroup` | `gather` |
|-|-------------|----------|
| On first error | cancels siblings, raises `ExceptionGroup` | other tasks keep running (leak) unless you cancel them |
| Collect errors as values | no | `return_exceptions=True` |
| Default | yes | only when you want "best effort, collect all results and errors" |

### Bounded concurrency

```python
async def fetch_all(urls: list[str], limit: int = 20) -> list[int]:
    sem = asyncio.Semaphore(limit)                 # never fire 10k requests at once

    async def bounded(client: httpx.AsyncClient, url: str) -> int:
        async with sem:
            return await fetch(client, url)

    async with httpx.AsyncClient() as client, asyncio.TaskGroup() as tg:
        tasks = [tg.create_task(bounded(client, u)) for u in urls]
    return [t.result() for t in tasks]
```

For pipelines, use `asyncio.Queue(maxsize=N)` with a fixed number of worker tasks;
`Queue.shutdown()` (3.13+) ends workers cleanly.

## Timeouts

```python
# GOOD (3.11+)
async with asyncio.timeout(5):
    data = await slow_call()

# Also fine for a single awaitable
data = await asyncio.wait_for(slow_call(), timeout=5)

# Deadline across several steps
async with asyncio.timeout_at(asyncio.get_running_loop().time() + 30):
    await step1()
    await step2()
```

Timeouts raise the builtin `TimeoutError`. Every network call needs a timeout somewhere: the
client (`httpx.AsyncClient(timeout=10)`) or an `asyncio.timeout` block.

## Cancellation rules

- Cancellation is delivered as `asyncio.CancelledError` at the next `await`. It is a
  `BaseException`, so `except Exception` does not catch it - good. Never swallow it:

```python
# BAD: the task can never be cancelled; TaskGroup/timeout hang or misbehave
try:
    await work()
except asyncio.CancelledError:
    pass

# GOOD: clean up, then re-raise
try:
    await work()
except asyncio.CancelledError:
    await release_resources()
    raise
```

- Use `try/finally` for cleanup; `finally` runs on cancellation.
- Shield only short, critical cleanup: `await asyncio.shield(commit())`.
- 3.15: `TaskGroup.cancel()` stops a whole group early (before that, raise a private exception
  inside the group and catch it outside).

## Fire-and-forget tasks

```python
# BAD: the loop keeps only a weak reference - task can be garbage-collected mid-flight,
# and its exception is never seen.
asyncio.create_task(send_metrics())

# GOOD: keep references and observe results
from collections.abc import Coroutine
from typing import Any

background: set[asyncio.Task[None]] = set()

def spawn(coro: Coroutine[Any, Any, None]) -> None:
    task = asyncio.create_task(coro)
    background.add(task)
    task.add_done_callback(background.discard)
```

Better: give the task an owner with a lifetime - a `TaskGroup` in the app's lifespan, or a real
job queue if the work must survive a restart.

## Never block the loop

```python
# BAD inside async def (ruff ASYNC210/230/251 catch many of these)
time.sleep(1)
requests.get(url)
open(path).read()           # small local files are tolerable; big ones are not
hashlib.scrypt(...)         # CPU-heavy
subprocess.run([...])

# GOOD
await asyncio.sleep(1)
await client.get(url)                                   # httpx.AsyncClient
text = await asyncio.to_thread(path.read_text, encoding="utf-8")
digest = await asyncio.to_thread(hashlib.scrypt, pw, salt=salt, n=2**14, r=8, p=1)
proc = await asyncio.create_subprocess_exec("git", "log", stdout=asyncio.subprocess.PIPE)
```

Debug a stalled loop with `PYTHONASYNCIODEBUG=1` (logs callbacks slower than 100 ms) and, on
3.14+, `python -m asyncio ps <PID>` / `python -m asyncio pstree <PID>` to see what every task is
awaiting.

## anyio (for libraries and backend-agnostic code)

anyio runs on asyncio or Trio, and its primitives have stricter structured-concurrency semantics.
FastAPI/Starlette and httpx use it internally.

```python
import anyio


async def main() -> None:
    limiter = anyio.CapacityLimiter(10)
    async with anyio.create_task_group() as tg:
        for i in range(100):
            tg.start_soon(worker, i, limiter)

    with anyio.fail_after(5):                         # raises TimeoutError
        await something()

    with anyio.move_on_after(1) as scope:             # silently stops
        await optional_thing()
    if scope.cancelled_caught:
        ...

    result = await anyio.to_thread.run_sync(blocking_fn, limiter=limiter)


async def worker(i: int, limiter: anyio.CapacityLimiter) -> None:
    async with limiter:
        await anyio.sleep(0.1)


anyio.run(main)
```

Write library code against anyio if callers may use Trio; write application code against plain
asyncio unless the framework already uses anyio.

## Sync and async boundaries

- Sync code calling async: `asyncio.run(coro)` once at the entry point. Never per call in a loop.
- Async code calling sync blocking: `asyncio.to_thread`.
- Threads submitting to a running loop: `asyncio.run_coroutine_threadsafe(coro, loop)`.
- Do not write "sync wrappers" that start an event loop inside library functions.

## Threads and processes

```python
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed


def resize(path: Path) -> Path: ...                   # CPU-bound, module-level (picklable)


def main(paths: list[Path]) -> None:
    with ProcessPoolExecutor() as pool:               # defaults to os.process_cpu_count()
        for out in pool.map(resize, paths, chunksize=16):
            print(out)

    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = {pool.submit(download, u): u for u in urls}
        for fut in as_completed(futures):
            url = futures[fut]
            try:
                fut.result()
            except OSError:
                logger.exception("download failed: %s", url)


if __name__ == "__main__":                            # required for process pools on spawn platforms
    main(...)
```

- Shared mutable state across threads needs a `threading.Lock`; prefer passing messages
  (`queue.Queue`) instead of sharing. On free-threaded builds, races that the GIL used to hide
  become real.
- Processes: arguments and results are pickled - send paths/IDs, not huge objects. Python 3.14
  changed the default start method on Linux from `fork` to `forkserver`; do not rely on globals
  inherited via fork.

## Testing async code

```python
import pytest


@pytest.mark.anyio                     # anyio plugin; set anyio_backend fixture to "asyncio" if needed
async def test_fetch_all() -> None:
    assert await fetch_all([]) == []
```

Or pytest-asyncio 1.x with `asyncio_mode = "auto"` in `[tool.pytest]`. Use `httpx.MockTransport`
or respx to fake HTTP, not real network calls.

## Checklist

- [ ] Every task has an owner (TaskGroup, lifespan, or a kept reference).
- [ ] Every network call has a timeout.
- [ ] Concurrency is bounded (Semaphore, CapacityLimiter, worker pool).
- [ ] No blocking calls in `async def` (ruff ASYNC rules on; CPU work offloaded).
- [ ] `CancelledError` is never swallowed.
- [ ] One shared client/pool per process, created at startup, closed at shutdown.

Sources:
- https://docs.python.org/3/library/asyncio-task.html
- https://docs.python.org/3/library/asyncio-dev.html
- https://docs.python.org/3/library/concurrent.futures.html
- https://docs.python.org/3/whatsnew/3.14.html
- https://docs.python.org/3.15/whatsnew/3.15.html
- https://anyio.readthedocs.io/en/stable/
- https://www.python.org/dev/peps/pep-0779/
- https://www.python.org/dev/peps/pep-0734/
