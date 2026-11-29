# Performance: measure first, then fix the hot spot

Order of operations, never skip a step:

1. Define the target ("p95 under 200 ms", "batch finishes in 10 min").
2. Reproduce with realistic data and measure the baseline.
3. Profile to find where time/memory actually goes.
4. Fix the biggest cost (usually algorithm, I/O pattern, or N+1 queries - not syntax).
5. Re-measure; keep a benchmark/regression test if it matters.

## Profilers

| Tool | Kind | Use for |
|------|------|---------|
| `python -m profiling.sampling` (3.15, "Tachyon") | sampling, low overhead | production-like runs, attach to live PIDs, flame graphs |
| `py-spy` | sampling, external | any Python version, attach to running servers, `py-spy dump` for hangs |
| `cProfile` (`profiling.tracing` in 3.15) | deterministic tracing | exact call counts in small runs; high overhead skews hot loops |
| `pyinstrument` | sampling, readable call tree | quick local investigation, async-aware |
| `scalene` | CPU + memory + GPU | separating Python time from native time |
| `tracemalloc` / `memray` | memory | leaks, peak memory, allocation sites |
| `timeit` / `pytest-benchmark` | microbenchmarks | comparing two implementations of one small function |

```bash
# Python 3.15+
python -m profiling.sampling run --flamegraph -o profile.html script.py
python -m profiling.sampling run -m mypackage.cli arg1
python -m profiling.sampling attach --live 12345          # TUI on a running process
python -m profiling.sampling run --async-aware script.py  # asyncio task-aware stacks

# Any version
uvx py-spy record -o profile.svg -- python script.py
uvx py-spy top --pid 12345
uv run python -m cProfile -o out.prof script.py && uvx snakeviz out.prof
uvx pyinstrument script.py

# Memory
uvx memray run script.py && uvx memray flamegraph memray-script.py.*.bin
```

```python
import timeit

print(timeit.timeit("sum(xs)", setup="xs = list(range(1000))", number=10_000))
```

Microbenchmark rules: same input sizes as production, warm caches, multiple repeats
(`timeit.repeat`), and report the minimum or median.

## The big wins (in rough order of payoff)

### 1. Algorithm and data structure

```python
# BAD: O(n*m) membership in a list
active = [u for u in users if u.id in banned_ids_list]

# GOOD: O(n) with a set
banned = set(banned_ids_list)
active = [u for u in users if u.id not in banned]
```

| Need | Use |
|------|-----|
| membership tests | `set` / `frozenset` / `dict` |
| FIFO queue / sliding window | `collections.deque` (O(1) both ends; `list.pop(0)` is O(n)) |
| priority queue / top-k | `heapq` (`heapq.nlargest(k, xs)`) |
| counting | `collections.Counter` |
| sorted insertion / range search | `bisect` (or `sortedcontainers`) |
| large numeric arrays | numpy / polars, not lists of floats |

### 2. I/O patterns

- Batch database work: one query with `IN`/join instead of a query per row (N+1). See the
  `databases` skill.
- Reuse HTTP connections: one `httpx.Client`/`AsyncClient` per process, not per request.
- Run independent I/O concurrently (asyncio TaskGroup, thread pool).
- Stream large files line by line or in chunks; do not `read()` gigabytes.
- Use columnar formats (Parquet) and lazy engines (polars `scan_parquet`, DuckDB) for analytics.

### 3. Avoid repeated work

```python
from functools import lru_cache

@lru_cache(maxsize=4096)
def compile_rule(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)
```

- Hoist invariant work out of loops (regex compile, attribute lookups in very hot loops,
  `datetime.now()` calls).
- Cache pure functions with `lru_cache`; cache HTTP/DB results with an explicit TTL store, not
  `lru_cache` (it never expires).

### 4. Vectorize numeric work

```python
# BAD: Python loop over a million rows
total = 0.0
for price, qty in zip(prices, qtys, strict=True):
    total += price * qty

# GOOD
import numpy as np
total = float(np.dot(np.asarray(prices), np.asarray(qtys)))

# GOOD (dataframes): expressions, never row-wise apply
import polars as pl
df = df.with_columns((pl.col("price") * pl.col("qty")).alias("amount"))
```

pandas: avoid `df.apply(axis=1)` and `iterrows`; use vectorized column operations. Prefer
polars or DuckDB for new analytics code on large data.

### 5. Language-level tweaks (only after profiling says so)

- Comprehensions and builtins (`sum`, `map`, `str.join`, `sorted(key=...)`) run in C.
- `"".join(parts)` instead of `+=` in loops.
- `__slots__` / `@dataclass(slots=True)` for millions of small objects (memory and attribute speed).
- Local variable binding in extremely hot loops (`append = out.append`) - rarely worth the readability cost.
- `str.translate`, `bytes` methods, `struct`, `array` for byte-level work.

### 6. Native speed when Python is the bottleneck

| Option | When |
|--------|------|
| Upgrade Python | 3.11-3.15 each brought 5-25% speedups; the 3.13+ experimental JIT and tail-call interpreter keep improving |
| numpy / polars / duckdb | numeric or tabular work |
| `ProcessPoolExecutor` | embarrassingly parallel CPU work |
| free-threaded 3.14t + threads | CPU parallelism with shared memory, if dependencies support it |
| Cython / mypyc | compiling existing typed Python modules |
| Rust via PyO3 + maturin | a small, well-defined hot kernel |
| PyPy | long-running pure-Python programs without heavy C extensions |

## Memory

```python
import tracemalloc

tracemalloc.start()
run()
snapshot = tracemalloc.take_snapshot()
for stat in snapshot.statistics("lineno")[:10]:
    print(stat)
```

Common causes: unbounded caches (`@cache`, module-level dicts), lists where generators would do,
pandas copies (`df2 = df[...]` chains), keeping references in closures/`lru_cache` on methods,
reading whole files into memory.

## Web/API latency checklist

- [ ] Profile one slow request (py-spy/Tachyon attached to the worker).
- [ ] Count DB queries per request; kill N+1 with eager loading.
- [ ] Check for blocking calls in `async def` handlers.
- [ ] Connection pools sized and reused (DB, HTTP).
- [ ] Response serialization: return Pydantic models with a declared response type (FastAPI
      serializes them in Rust) rather than building huge dicts by hand.
- [ ] Cache only after the above, with explicit invalidation.

## Pitfalls

- Optimizing without a profile: the slow part is almost never where you guess.
- Benchmarking on tiny inputs: constant factors dominate and hide O(n^2).
- Measuring with debug settings (`PYTHONASYNCIODEBUG`, coverage, `-X dev`) left on.
- Parallelizing an I/O-bound task with processes, or a CPU-bound one with asyncio.
- Caching mutable return values that callers then modify.

Sources:
- https://docs.python.org/3.15/library/profiling.sampling.html
- https://docs.python.org/3/library/profile.html
- https://docs.python.org/3/library/tracemalloc.html
- https://docs.python.org/3/library/timeit.html
- https://github.com/benfred/py-spy
- https://bloomberg.github.io/memray/
- https://wiki.python.org/moin/TimeComplexity
- https://docs.pola.rs/
