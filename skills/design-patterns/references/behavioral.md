# Behavioral patterns (GoF)

Behavioral patterns spread responsibility between objects. With first-class functions,
generators, `match` and discriminated unions, most of them become a callable, a dict of callables,
or a generator. Use the class form when the behavior carries state or needs several methods.

Format for each pattern: intent, use when, skip when (with the simpler form), Python 3.12+,
TypeScript (strict), and where it shows up in real libraries.

---

## Chain of Responsibility

**Intent.** Pass a request along a chain of handlers; each one handles it, changes it, or passes it on.

**Use when.** Several independent steps may each act on or reject a request (auth, rate limit,
logging), and the set or order is configured per deployment.

**Skip when.** The steps are fixed. Simpler form first: call them in sequence in one function.
For web stacks, use the framework's middleware instead of rolling your own (see the
pipeline/middleware section in `extensibility.md`).

```python
from collections.abc import Callable

type Handler = Callable[[dict], dict | None]  # None = "not mine, pass on"

def first_match(handlers: list[Handler], event: dict) -> dict:
    for h in handlers:
        if (result := h(event)) is not None:
            return result
    raise LookupError(f"no handler for {event.get('type')!r}")
```

```typescript
type Handler<Req, Res> = (req: Req, next: () => Promise<Res>) => Promise<Res>;

function chain<Req, Res>(handlers: Handler<Req, Res>[], final: (r: Req) => Promise<Res>) {
  return (req: Req): Promise<Res> => {
    const run = (i: number): Promise<Res> =>
      i === handlers.length ? final(req) : handlers[i](req, () => run(i + 1));
    return run(0);
  };
}
```

**In the wild.** Starlette/FastAPI and Express/Hono middleware, Python `logging` (records
propagate up the logger hierarchy), DOM event bubbling, Django middleware, LangChain v1 agent
middleware (`wrap_model_call` nests like function calls).

---

## Command

**Intent.** Turn a request into a value so you can queue, log, retry, undo or send it.

**Use when.** You need undo/redo, a job queue, an audit log of actions, or to serialize work for
another process.

**Skip when.** You only need to defer a call. Simpler form first: a closure or
`functools.partial`. Make it a data object only when it must be stored, sent, or undone.

```python
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True, slots=True)
class RenameFile:          # serializable command: a job queue can store it as JSON
    src: str
    dst: str

@dataclass(frozen=True, slots=True)
class DeleteFile:
    path: str

type Command = RenameFile | DeleteFile

def execute(cmd: Command) -> None:
    match cmd:
        case RenameFile(src, dst):
            Path(src).rename(dst)
        case DeleteFile(path):
            Path(path).unlink(missing_ok=True)
```

```typescript
interface Command { do(): void; undo(): void }

class History {
  #done: Command[] = [];
  #undone: Command[] = [];
  run(c: Command) { c.do(); this.#done.push(c); this.#undone.length = 0; }
  undo() { const c = this.#done.pop(); if (c) { c.undo(); this.#undone.push(c); } }
  redo() { const c = this.#undone.pop(); if (c) { c.do(); this.#done.push(c); } }
}
```

**In the wild.** Redux actions, Celery/RQ/arq tasks, Click/Typer commands, VS Code commands,
`functools.partial`, CQRS commands (see `enterprise.md`), Alembic migrations (`upgrade`/`downgrade`).

---

## Interpreter

**Intent.** Represent a small language as a grammar of node types and evaluate it by walking them.

**Use when.** Users write expressions in a small DSL (filter rules, feature flags, formulas) that
must be safe to evaluate.

**Skip when.** An existing format covers it: JSON Logic, JMESPath, CEL, SQL via DuckDB, or a
parser library (Lark, Chevrotain). Never use `eval` on user input. Simpler form first: a dict
or JSON tree interpreted by one `match`.

```python
type Expr = int | tuple[str, "Expr", "Expr"]  # ("+", 1, ("*", 2, 3))

def evaluate(e: Expr) -> int:
    match e:
        case int(n):
            return n
        case ("+", a, b):
            return evaluate(a) + evaluate(b)
        case ("*", a, b):
            return evaluate(a) * evaluate(b)
        case _:
            raise ValueError(f"bad expression: {e!r}")

assert evaluate(("+", 1, ("*", 2, 3))) == 7
```

```typescript
type Expr = number | { op: "+" | "*"; a: Expr; b: Expr };

const evaluate = (e: Expr): number =>
  typeof e === "number" ? e
  : e.op === "+" ? evaluate(e.a) + evaluate(e.b)
  : evaluate(e.a) * evaluate(e.b);
```

**In the wild.** `re` compiled patterns, SQLAlchemy expression trees compiled per dialect,
`ast.literal_eval`, Polars expressions (`pl.col("a") + 1` builds a tree, the engine evaluates it),
Jinja templates.

---

## Iterator

**Intent.** Walk a collection without exposing its internals.

**Use when.** Always, but through the language feature, not the pattern.

**Skip when.** Never write `has_next()`/`next()` classes. Simpler form first: a generator
(`yield`) in Python, a generator function or `[Symbol.iterator]` in TypeScript. Use `async`
generators for paginated APIs.

```python
from collections.abc import AsyncIterator
import httpx

async def all_items(client: httpx.AsyncClient, url: str) -> AsyncIterator[dict]:
    while url:
        r = await client.get(url)
        r.raise_for_status()
        body = r.json()
        for item in body["items"]:
            yield item
        url = body.get("next")  # None ends the loop

# from itertools import batched  (3.12) -- chunk any iterable: batched(rows, 500)
```

```typescript
async function* allItems(url: string | null): AsyncGenerator<Item> {
  while (url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const body = (await res.json()) as { items: Item[]; next: string | null };
    yield* body.items;
    url = body.next;
  }
}
for await (const item of allItems("/api/items")) { /* ... */ }
```

**In the wild.** Python iteration protocol and `itertools`, JS iteration protocols, SQLAlchemy
`session.scalars(stmt)` (iterable `ScalarResult`), `Result.partitions()`, Polars `iter_slices`,
PyTorch `DataLoader`, AWS SDK paginators.

---

## Mediator

**Intent.** Put the interactions between many components in one object so they do not reference
each other directly.

**Use when.** N components each talk to many others (form fields that enable, disable and
validate each other), and the web of references is getting tangled.

**Skip when.** Two or three components: let the parent coordinate. In React, lifting state up to
the common parent *is* the mediator. A global event bus used as a mediator hides control flow;
prefer an explicit coordinator with named methods.

```python
class CheckoutForm:  # mediator: fields do not know about each other
    def __init__(self) -> None:
        self.country = ""
        self.state_enabled = False
        self.shipping_options: list[str] = []

    def country_changed(self, country: str) -> None:
        self.country = country
        self.state_enabled = country == "US"
        self.shipping_options = ["ground", "air"] if country == "US" else ["intl"]
```

```typescript
// React: the parent mediates; children only receive props and callbacks.
function Checkout() {
  const [country, setCountry] = useState("");
  const stateEnabled = country === "US"; // derived, not synced
  return (<>
    <CountrySelect value={country} onChange={setCountry} />
    <StateSelect disabled={!stateEnabled} />
  </>);
}
```

**In the wild.** Redux/Zustand stores, an air-traffic controller style orchestrator in a saga
(see `resilience.md`), MediatR (.NET), LangGraph's graph routing between nodes.

---

## Memento

**Intent.** Capture an object's state so you can restore it later, without exposing internals.

**Use when.** Undo, snapshots, checkpoints, optimistic UI rollback.

**Skip when.** State is already immutable: then a memento is just keeping the old value. Simpler
form first: keep a list of previous immutable states.

```python
from dataclasses import dataclass, replace

@dataclass(frozen=True, slots=True)
class Doc:
    text: str = ""
    cursor: int = 0

history: list[Doc] = [Doc()]
history.append(replace(history[-1], text="hello", cursor=5))
history.pop()                      # undo
```

```typescript
// TanStack Query optimistic update: snapshot, apply, roll back on error.
useMutation({
  mutationFn: updateTodo,
  onMutate: async (next) => {
    await qc.cancelQueries({ queryKey: ["todos"] });
    const previous = qc.getQueryData<Todo[]>(["todos"]);         // the memento
    qc.setQueryData<Todo[]>(["todos"], (old = []) => old.map((t) => (t.id === next.id ? next : t)));
    return { previous };
  },
  onError: (_err, _next, ctx) => qc.setQueryData(["todos"], ctx?.previous),
  onSettled: () => qc.invalidateQueries({ queryKey: ["todos"] }),
});
```

**In the wild.** LangGraph checkpointers, PyTorch `state_dict()`/`load_state_dict()`, Immer
patches, editor undo stacks, database savepoints (`session.begin_nested()`).

---

## Observer

**Intent.** Let objects subscribe to changes of another object and be notified.

**Use when.** One producer, several consumers in the same process, and the producer should not
know who listens (UI state, progress callbacks).

**Skip when.** There is one listener: pass a callback. Across processes, use pub/sub on a broker
(see `extensibility.md`). Always return an unsubscribe function, or listeners leak.

```python
from collections.abc import Callable

class Observable[T]:
    def __init__(self, value: T) -> None:
        self._value = value
        self._subs: list[Callable[[T], None]] = []

    def subscribe(self, fn: Callable[[T], None]) -> Callable[[], None]:
        self._subs.append(fn)
        return lambda: self._subs.remove(fn)

    def set(self, value: T) -> None:
        self._value = value
        for fn in list(self._subs):  # copy: a listener may unsubscribe during the loop
            fn(value)
```

```typescript
const target = new EventTarget(); // built in, typed via CustomEvent<T>
const ac = new AbortController();
target.addEventListener("progress", (e) => console.log((e as CustomEvent<number>).detail),
  { signal: ac.signal });
target.dispatchEvent(new CustomEvent("progress", { detail: 42 }));
ac.abort(); // removes every listener registered with this signal
```

**In the wild.** DOM events, Node `EventEmitter`, Zustand `subscribe`, RxJS, signals (Solid,
Preact, Angular), SQLAlchemy ORM events (`event.listen`), `blinker` signals (Flask), tqdm callbacks.

---

## State

**Intent.** Let an object change behavior when its internal state changes, with explicit
transitions.

**Use when.** An entity has a lifecycle with rules (order: draft, paid, shipped, cancelled), and
invalid transitions must be impossible or loudly rejected.

**Skip when.** Two states: a boolean. Simpler form first: an `Enum` plus a transition table
(dict). Use one class per state only when each state has substantially different behavior.
For complex UI flows, use XState rather than hand-rolling.

```python
from enum import StrEnum

class Status(StrEnum):
    DRAFT = "draft"
    PAID = "paid"
    SHIPPED = "shipped"
    CANCELLED = "cancelled"

TRANSITIONS: dict[Status, set[Status]] = {
    Status.DRAFT: {Status.PAID, Status.CANCELLED},
    Status.PAID: {Status.SHIPPED, Status.CANCELLED},
    Status.SHIPPED: set(),
    Status.CANCELLED: set(),
}

def transition(current: Status, target: Status) -> Status:
    if target not in TRANSITIONS[current]:
        raise ValueError(f"cannot go from {current} to {target}")
    return target
```

```typescript
// Discriminated union: each state carries only the data valid in that state.
type Fetch<T> =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "success"; data: T }
  | { status: "error"; error: Error };
// Impossible states (data while loading) cannot be constructed.
```

**In the wild.** TanStack Query `status`, XState, `asyncio.Task` states, TCP state machines,
LangGraph conditional edges, Stripe PaymentIntent statuses.

---

## Strategy

**Intent.** Make an algorithm swappable behind a common signature.

**Use when.** Callers pick among interchangeable algorithms (pricing rules, compression, ranking).

**Skip when.** Always start with the simpler form: pass a function. `sorted(key=...)` is a strategy.
A `Strategy` interface with one method is a function with extra steps. Use a Protocol with
several methods only when the strategy needs more than one operation or holds configuration.

```python
from collections.abc import Callable

type Pricing = Callable[[float], float]

PRICING: dict[str, Pricing] = {
    "standard": lambda p: p,
    "member": lambda p: p * 0.9,
    "black_friday": lambda p: max(p * 0.5, 1.0),
}

def checkout(total: float, plan: str) -> float:
    return round(PRICING[plan](total), 2)
```

```typescript
const pricing = {
  standard: (p: number) => p,
  member: (p: number) => p * 0.9,
} satisfies Record<string, (p: number) => number>;

const checkout = (total: number, plan: keyof typeof pricing) => pricing[plan](total);
```

**In the wild.** `sorted(key=)`, `Array.prototype.sort(compareFn)`, scikit-learn estimators passed
to `GridSearchCV`, PyTorch optimizers and loss functions, Passport.js strategies, httpx `auth=`
(an `httpx.Auth` flow), Pydantic custom validators.

---

## Template Method

**Intent.** A base class fixes the steps of an algorithm; subclasses fill in some steps.

**Use when.** A framework owns the control flow and you plug in hooks (test setup/teardown,
request lifecycle).

**Skip when.** You write the "framework" yourself and it has one or two variants. Simpler form
first: a function that takes the varying steps as callables. Inheritance-based templates couple
subclasses to base-class internals (the fragile base class problem).

```python
from collections.abc import Callable, Iterable

def run_etl[Raw, Row](
    extract: Callable[[], Iterable[Raw]],
    transform: Callable[[Raw], Row | None],
    load: Callable[[list[Row]], None],
) -> int:
    rows = [r for raw in extract() if (r := transform(raw)) is not None]
    load(rows)
    return len(rows)
```

```typescript
// When a framework owns the flow, the hook form is fine:
abstract class Job {
  async run() { await this.setup(); try { await this.execute(); } finally { await this.teardown(); } }
  protected async setup() {}
  protected abstract execute(): Promise<void>;
  protected async teardown() {}
}
```

**In the wild.** `unittest.TestCase.setUp/tearDown`, `torch.nn.Module.forward` (called by
`__call__` with hooks around it), PyTorch Lightning `training_step`, `http.server.BaseHTTPRequestHandler.do_GET`,
`ast.NodeVisitor.generic_visit`, React class lifecycle methods (legacy).

---

## Visitor

**Intent.** Add operations over a fixed set of node types without editing the node classes.

**Use when.** The node set is stable and the operations grow (AST passes: type check, pretty
print, optimize).

**Skip when.** In Python 3.10+ and TypeScript, structural `match` / a `switch` over a
discriminated union is the visitor, with exhaustiveness checking. Use `functools.singledispatch`
to add type-based operations open for extension. Double-dispatch `accept(visitor)` classes are
rarely needed.

```python
import ast

class CallCounter(ast.NodeVisitor):  # stdlib visitor: visit_<NodeType> methods
    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name):
            self.calls[node.func.id] = self.calls.get(node.func.id, 0) + 1
        self.generic_visit(node)

counter = CallCounter()
counter.visit(ast.parse("print(len(x)); print(1)"))
assert counter.calls == {"print": 2, "len": 1}
```

```typescript
type Shape = { kind: "circle"; r: number } | { kind: "rect"; w: number; h: number };

function area(s: Shape): number {
  switch (s.kind) {
    case "circle": return Math.PI * s.r ** 2;
    case "rect": return s.w * s.h;
    default: { const never: never = s; return never; } // compile error if a kind is missing
  }
}
```

**In the wild.** `ast.NodeVisitor`/`NodeTransformer`, Babel and ESLint visitors, the TypeScript
compiler API `forEachChild`, libcst, SQLAlchemy compiler `visit_*` methods.

---

Sources:
- https://docs.python.org/3/reference/compound_stmts.html#the-match-statement
- https://docs.python.org/3/library/ast.html#ast.NodeVisitor
- https://docs.python.org/3/library/functools.html#functools.singledispatch
- https://docs.python.org/3/library/itertools.html#itertools.batched
- https://developer.mozilla.org/en-US/docs/Web/API/EventTarget/addEventListener (signal option)
- https://tanstack.com/query/latest/docs/framework/react/guides/optimistic-updates
- https://www.typescriptlang.org/docs/handbook/2/narrowing.html#exhaustiveness-checking
- https://docs.langchain.com/oss/python/langchain/middleware/custom
- https://docs.sqlalchemy.org/en/20/orm/events.html
