# Structural patterns (GoF)

Structural patterns decide how objects plug together. In Python and TypeScript, structural typing
(`typing.Protocol`, TS interfaces) removes most of the need for shared base classes: an adapter
just has to have the right shape.

Format for each pattern: intent, use when, skip when (with the simpler form), Python 3.12+,
TypeScript (strict), and where it shows up in real libraries.

---

## Adapter

**Intent.** Make an existing interface fit the one your code expects, without changing either side.

**Use when.** You wrap a third-party SDK behind your own port (so it can be swapped or faked), or
you join two libraries whose shapes differ.

**Skip when.** The mismatch is one renamed argument. Simpler form first: a function or a lambda at
the call site. Do not wrap an SDK "in case we switch vendors" when there is one vendor and no test
that needs a fake (see premature abstraction in `anti-patterns.md`).

```python
from typing import Protocol
import httpx

class Geocoder(Protocol):  # the port your code depends on
    def locate(self, address: str) -> tuple[float, float] | None: ...

class NominatimGeocoder:  # adapter: satisfies the Protocol structurally, no inheritance
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def locate(self, address: str) -> tuple[float, float] | None:
        r = self._client.get("https://nominatim.openstreetmap.org/search",
                             params={"q": address, "format": "json", "limit": 1})
        r.raise_for_status()
        hits = r.json()
        return (float(hits[0]["lat"]), float(hits[0]["lon"])) if hits else None
```

```typescript
interface Logger { info(msg: string, fields?: Record<string, unknown>): void }

// Adapt pino (object first, message second) to our message-first port.
import pino from "pino";
const p = pino();
export const logger: Logger = { info: (msg, fields = {}) => p.info(fields, msg) };
```

**In the wild.** `httpx` transports (`httpx.MockTransport`, `ASGITransport` adapt an app or a
function to the transport interface), SQLAlchemy DBAPI dialects, `pandas.read_*` readers,
LangChain chat-model integrations (each provider adapted to `BaseChatModel`), Prisma driver adapters.

---

## Bridge

**Intent.** Split one class hierarchy into two independent ones (what it does vs how it is done),
connected by composition, so they vary separately.

**Use when.** You would otherwise need N x M subclasses (three exporters times four storage
backends = twelve classes).

**Skip when.** One of the two dimensions has one member. Simpler form first: pass the
implementation in as a constructor argument. That composition is the whole pattern.

```python
import logging

# logging is the canonical bridge: Handlers (where) x Formatters (how) compose freely.
handler = logging.StreamHandler()
handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
logging.getLogger("app").addHandler(handler)
```

```typescript
interface Renderer { line(x1: number, y1: number, x2: number, y2: number): void }

class Chart {
  constructor(private readonly renderer: Renderer) {} // abstraction holds the implementor
  drawAxis() { this.renderer.line(0, 0, 100, 0); this.renderer.line(0, 0, 0, 100); }
}

new Chart(svgRenderer).drawAxis();
new Chart(canvasRenderer).drawAxis(); // charts and renderers vary independently
```

**In the wild.** Python `logging` (Handler x Formatter), SQLAlchemy (ORM over Core over dialect),
React (component model) x renderers (`react-dom`, React Native), `fsspec` (file API x backends).

---

## Composite

**Intent.** Treat a single item and a group of items through the same interface, as a tree.

**Use when.** The data really is a tree (file systems, UI trees, ASTs, nested permissions) and
callers should not care whether they hold a leaf or a branch.

**Skip when.** The structure is flat or two fixed levels. Simpler form first: a recursive type
alias plus one recursive function; no class hierarchy needed.

```python
from dataclasses import dataclass, field

@dataclass(slots=True)
class File:
    name: str
    size: int

@dataclass(slots=True)
class Dir:
    name: str
    children: list["Node"] = field(default_factory=list)

type Node = File | Dir

def total_size(node: Node) -> int:
    match node:
        case File(size=size):
            return size
        case Dir(children=children):
            return sum(total_size(c) for c in children)
```

```typescript
type Node =
  | { kind: "file"; name: string; size: number }
  | { kind: "dir"; name: string; children: Node[] };

const totalSize = (n: Node): number =>
  n.kind === "file" ? n.size : n.children.reduce((acc, c) => acc + totalSize(c), 0);
```

Pitfall: deep trees hit Python's recursion limit (default 1000). For untrusted or very deep input,
iterate with an explicit stack.

**In the wild.** The DOM, React element trees, `ast` nodes, `torch.nn.Module` (modules contain
modules; `.parameters()` recurses), `pathlib` directory walks, LangGraph subgraphs.

---

## Decorator (structural)

**Intent.** Wrap an object to add behavior while keeping the same interface, so wrappers stack.

**Use when.** You need to add cross-cutting behavior (caching, logging, retry, metrics) to an
object or function without touching it, and choose the combination at runtime.

**Skip when.** The behavior is always on: put it in the function. Do not confuse with the Python
`@decorator` syntax: Python decorators are the function form of this pattern; the GoF form wraps
objects. Simpler form first: a higher-order function.

```python
import functools, time
from collections.abc import Callable

def timed[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    @functools.wraps(fn)  # keep __name__, __doc__, __wrapped__
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        t0 = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            log.info("%s took %.3fs", fn.__qualname__, time.perf_counter() - t0)
    return wrapper
```

```python
# Object form: same interface, wraps another implementation.
class CachedGeocoder:
    def __init__(self, inner: Geocoder) -> None:
        self._inner = inner
        self._cache: dict[str, tuple[float, float] | None] = {}

    def locate(self, address: str) -> tuple[float, float] | None:
        if address not in self._cache:
            self._cache[address] = self._inner.locate(address)
        return self._cache[address]
```

```typescript
const withTiming = <A extends unknown[], R>(name: string, fn: (...a: A) => Promise<R>) =>
  async (...args: A): Promise<R> => {
    const t0 = performance.now();
    try { return await fn(...args); }
    finally { console.info(`${name} ${(performance.now() - t0).toFixed(1)}ms`); }
  };
```

Pitfall: a Python decorator without `functools.wraps` breaks introspection, which FastAPI,
pytest and Typer rely on to read signatures. Use `ParamSpec` (`[**P, R]` in 3.12 syntax) to keep
the wrapped signature visible to type checkers.

**In the wild.** `functools.lru_cache`, `functools.wraps`, `io.BufferedReader(raw)` and
`io.TextIOWrapper(buffered)` stacking, `tenacity.retry`, `@app.get(...)` in FastAPI,
TS 5 standard decorators, `gzip.GzipFile(fileobj=...)`.

---

## Facade

**Intent.** Give a simple entry point to a complicated subsystem.

**Use when.** Callers keep repeating the same multi-step dance with several low-level objects.

**Skip when.** The subsystem is already simple. Simpler form first: a module with a few functions.
A facade is usually just that. Keep the low-level API reachable for the 10 percent case.

```python
# A facade is a function that hides the steps.
import duckdb

def query_parquet(glob: str, sql: str) -> "polars.DataFrame":
    with duckdb.connect() as con:
        con.read_parquet(glob).create_view("t")  # no string-built SQL for the path
        return con.sql(sql).pl()
```

```typescript
// One call for "upload a file": presign, PUT, confirm.
export async function uploadFile(file: File): Promise<string> {
  const { url, key } = await api.presign(file.name, file.type);
  const res = await fetch(url, { method: "PUT", body: file });
  if (!res.ok) throw new Error(`upload failed: ${res.status}`);
  await api.confirm(key);
  return key;
}
```

**In the wild.** `requests`/`httpx` over raw sockets and TLS, `pathlib` over `os`/`os.path`,
`subprocess.run` over `Popen`, `pandas.read_csv`, `fetch()` over streams and headers, Prisma Client
over SQL and the query engine.

---

## Flyweight

**Intent.** Share immutable state between many objects to cut memory.

**Use when.** You have very many objects (100k plus) with mostly repeated, immutable parts, and a
memory profile proves it matters.

**Skip when.** You have not measured. Simpler form first: `sys.intern`, `__slots__`, a categorical
dtype, or `functools.cache` on a constructor. For tabular data, a columnar format (pandas
categoricals, Polars `Categorical`/`Enum`, Arrow dictionary encoding) is the flyweight done for you.

```python
from dataclasses import dataclass
from functools import cache

@dataclass(frozen=True, slots=True)  # must be immutable to be shared safely
class Glyph:
    char: str
    font: str
    size: int

@cache  # same arguments return the same shared instance
def glyph(char: str, font: str, size: int) -> Glyph:
    return Glyph(char, font, size)

assert glyph("a", "Inter", 12) is glyph("a", "Inter", 12)
```

```typescript
const glyphs = new Map<string, Readonly<{ char: string; font: string }>>();
export function glyph(char: string, font: string) {
  const key = `${font}:${char}`;
  let g = glyphs.get(key);
  if (!g) glyphs.set(key, (g = Object.freeze({ char, font })));
  return g;
}
```

Pitfall: shared mutable flyweights are a shared-state bug. Freeze them.

**In the wild.** CPython small-int cache and `sys.intern`, JavaScript engines' string interning,
pandas `category` dtype, Arrow dictionary arrays, the `@cache`d instances above.

---

## Proxy

**Intent.** Stand in for another object to control access: lazy loading, access checks, remote
calls, recording calls.

**Use when.** The real object is expensive, remote, or guarded, and callers should not notice.

**Skip when.** A plain function call would do. Simpler form first: `functools.cached_property` for
lazy fields, or an explicit `load()` call. Proxies that hide I/O behind attribute access cause N+1
query bugs and surprise latency; prefer explicit loading in hot paths.

```python
from functools import cached_property

class Report:
    def __init__(self, path: str) -> None:
        self.path = path

    @cached_property  # lazy proxy for one expensive attribute
    def frame(self) -> "polars.DataFrame":
        import polars as pl
        return pl.read_parquet(self.path)
```

```typescript
// Read-only guard over any object, via the built-in Proxy.
function readonlyView<T extends object>(target: T): Readonly<T> {
  return new Proxy(target, {
    set: () => { throw new TypeError("read-only"); },
    deleteProperty: () => { throw new TypeError("read-only"); },
  });
}
```

**In the wild.** SQLAlchemy lazy-loaded relationships (and why 2.0 docs push `selectinload`
and `raiseload` instead), `unittest.mock.Mock`, Vue 3 and MobX reactivity (`Proxy`), Immer drafts,
RPC stubs (gRPC, tRPC clients), `weakref.proxy`.

---

Sources:
- https://docs.python.org/3/library/typing.html#typing.Protocol
- https://docs.python.org/3/library/functools.html
- https://docs.python.org/3/library/logging.html
- https://docs.python.org/3/whatsnew/3.12.html (PEP 695 type parameter syntax)
- https://www.python-httpx.org/advanced/transports/
- https://docs.sqlalchemy.org/en/20/orm/queryguide/relationships.html
- https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Proxy
- https://www.typescriptlang.org/docs/handbook/release-notes/typescript-5-0.html (decorators)
