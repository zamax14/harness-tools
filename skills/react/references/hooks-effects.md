# Hooks, effects, derived state, keys

## Rules of Hooks (enforced by `eslint-plugin-react-hooks`)

- Call hooks at the top level of a component or a custom hook (`useXxx`), in the same order every
  render. Not in conditions, loops, nested functions, `try/catch`, or after an early `return`.
- `use(promiseOrContext)` is the exception: it can be called inside `if`/loops (still not in
  `try/catch`).
- Custom hooks share logic, not state: each call has its own state.

```tsx
// Bad: hook after early return
function Profile({ user }: { user: User | null }) {
  if (!user) return null;
  const [tab, setTab] = useState("posts"); // order changes when user toggles
}

// Good
function Profile({ user }: { user: User | null }) {
  const [tab, setTab] = useState("posts");
  if (!user) return null;
  // ...
}
```

Lint config (flat): `reactHooks.configs.flat.recommended` from `eslint-plugin-react-hooks`
(includes `rules-of-hooks`, `exhaustive-deps`); `recommended-latest` adds the React Compiler
rules (`purity`, `refs`, `set-state-in-render`, `set-state-in-effect`, `immutability`, ...). Treat
`exhaustive-deps` warnings as errors - silencing it causes stale-closure bugs.

## You might not need an Effect

Effects are an escape hatch to synchronize with something outside React. If no external system
is involved, you do not need one.

### Derived state: compute during render

```tsx
// Bad: extra render, can be out of sync for a frame, more code
const [fullName, setFullName] = useState("");
useEffect(() => setFullName(`${first} ${last}`), [first, last]);

// Good
const fullName = `${first} ${last}`;

// Expensive derivation: the Compiler memoizes automatically; without it:
const visible = useMemo(() => filterTodos(todos, filter), [todos, filter]);
```

### Event-specific logic belongs in handlers

```tsx
// Bad: runs on mount if `submitted` restored, and the "why" is lost
useEffect(() => {
  if (submitted) { post("/api/register", data); showToast("Registered"); }
}, [submitted]);

// Good
async function handleSubmit() {
  await post("/api/register", data);
  showToast("Registered");
}
```

Rule of thumb: if the code runs *because the user did something*, it goes in the handler. If it
runs *because the component is on screen*, it may be an Effect.

### Resetting state on prop change: use `key`

```tsx
// Bad
function Editor({ docId }: { docId: string }) {
  const [draft, setDraft] = useState("");
  useEffect(() => setDraft(""), [docId]);
}

// Good: a new key = a new component instance with fresh state
<Editor key={docId} docId={docId} />
```

Adjusting *part* of the state when a prop changes: store the previous prop and compare during
render (rare; prefer restructuring):

```tsx
const [prevItems, setPrevItems] = useState(items);
if (items !== prevItems) {
  setPrevItems(items);
  setSelection(null);
}
```

### Chains of Effects

```tsx
// Bad: effect A sets state that triggers effect B that sets state ...
useEffect(() => { if (card.gold) setGoldCount((c) => c + 1); }, [card]);
useEffect(() => { if (goldCount > 3) setRound((r) => r + 1); }, [goldCount]);

// Good: compute the next state in the handler in one go
function placeCard(next: Card) {
  setCard(next);
  if (next.gold) {
    if (goldCount < 3) setGoldCount(goldCount + 1);
    else { setGoldCount(0); setRound(round + 1); }
  }
}
```

### Notifying parents

```tsx
// Bad
useEffect(() => onChange(isOn), [isOn, onChange]);

// Good: update both in the same event
function toggle() {
  const next = !isOn;
  setIsOn(next);
  onChange(next);
}
// Better: make it controlled - parent owns the state
```

## Effects that are legitimate

```tsx
// Subscribing to an external store: prefer useSyncExternalStore
function useOnlineStatus() {
  return useSyncExternalStore(
    (cb) => {
      window.addEventListener("online", cb);
      window.addEventListener("offline", cb);
      return () => { window.removeEventListener("online", cb); window.removeEventListener("offline", cb); };
    },
    () => navigator.onLine,
    () => true, // server snapshot
  );
}

// Syncing a non-React widget
useEffect(() => {
  const map = new MapLibre({ container: ref.current!, center });
  return () => map.remove(); // always clean up
}, []);

// Connection that depends on props
useEffect(() => {
  const conn = createConnection(roomId);
  conn.connect();
  return () => conn.disconnect();
}, [roomId]);
```

Every Effect that subscribes, connects, or starts a timer returns a cleanup. Strict Mode runs
mount -> unmount -> mount in development to prove the cleanup works; do not "fix" double effects
by disabling Strict Mode or adding `didRun` refs.

## `useEffectEvent` (React 19.2): read latest values without re-running

```tsx
import { useEffect, useEffectEvent } from "react";

function ChatRoom({ roomId, theme }: { roomId: string; theme: Theme }) {
  // Not reactive: always sees the latest theme, never causes reconnect
  const onConnected = useEffectEvent(() => showNotification("Connected", theme));

  useEffect(() => {
    const conn = createConnection(roomId);
    conn.on("connected", () => onConnected());
    conn.connect();
    return () => conn.disconnect();
  }, [roomId]); // theme intentionally not a dependency; Effect Events are never deps
}
```

Use it only for logic called *from inside* Effects. Do not pass Effect Events to children or call
them during render. It replaces the old "ref holding the latest callback" pattern.

## Fetching in Effects (if you truly must)

Prefer Server Components or TanStack Query. If a tiny app has neither, at least handle races:

```tsx
useEffect(() => {
  const ctrl = new AbortController();
  fetch(`/api/items?q=${encodeURIComponent(q)}`, { signal: ctrl.signal })
    .then((r) => r.json())
    .then(setItems)
    .catch((e) => { if (e.name !== "AbortError") setError(e); });
  return () => ctrl.abort();
}, [q]);
```

## State updates

- State is a snapshot per render: `setCount(count + 1)` twice increments once. Use updater
  functions when the next state depends on the previous: `setCount((c) => c + 1)`.
- Never mutate state: `setTodos([...todos, t])`, `setUser({ ...user, name })`,
  `todos.toSorted()`/`toSpliced()`/`with()` (non-mutating ES2023 methods). Consider Immer for
  deep updates.
- Group related state into one object or a reducer; avoid contradictory booleans
  (`isLoading` + `isError`) - use a status union.
- `useReducer` when the next state depends on several values or many event types update it.

## Refs

- `useRef` for values that do not affect rendering (timers, DOM nodes, previous values).
- Do not read or write `ref.current` during render (except lazy init); the compiler lint
  `refs` flags this.
- Ref callbacks may return a cleanup function (React 19):

```tsx
<div ref={(node) => {
  const ro = new ResizeObserver(onResize);
  ro.observe(node);
  return () => ro.disconnect();
}} />
```

## Keys

```tsx
// Bad: index keys - reordering/inserting moves state (input values, focus) to the wrong row
{todos.map((t, i) => <TodoRow key={i} todo={t} />)}

// Bad: new key every render - remounts every row, loses state, slow
{todos.map((t) => <TodoRow key={crypto.randomUUID()} todo={t} />)}

// Good: stable ID from data (generate it when the item is created, not when rendered)
{todos.map((t) => <TodoRow key={t.id} todo={t} />)}
```

Index keys are acceptable only for static lists that never reorder and have no state.
Keys only need to be unique among siblings. Fragments in lists: `<Fragment key={id}>`.

## `<Activity>` (React 19.2)

```tsx
<Activity mode={tab === "settings" ? "visible" : "hidden"}>
  <Settings />
</Activity>
```

Hidden content keeps its state, is hidden with `display: none`, unmounts its Effects, and
renders at low priority. Use it for tabs/back-navigation instead of conditional rendering when
preserving state (scroll, form input) matters.

## Custom hooks

- Extract when logic with state/effects is reused or when it names a concept
  (`useOnlineStatus`, `useDebouncedValue`). Do not extract single `useState` calls.
- Name starts with `use`; returns values, not JSX.
- Avoid "lifecycle" hooks (`useMount`, `useUpdateEffect`) - they hide missing dependencies.

## Checklist

- [ ] No Effect derives state, handles a user event, or fetches server data.
- [ ] Every Effect with a subscription/timer/connection has a cleanup.
- [ ] `exhaustive-deps` clean without disables.
- [ ] Lists keyed by stable data IDs.
- [ ] No state mirroring props; resets via `key`.
- [ ] Updater functions for state that depends on previous state.

Sources:
- https://react.dev/learn/you-might-not-need-an-effect
- https://react.dev/reference/rules/rules-of-hooks
- https://react.dev/reference/react/useEffectEvent
- https://react.dev/reference/react/Activity
- https://react.dev/reference/react/useSyncExternalStore
- https://react.dev/blog/2025/10/01/react-19-2
- https://react.dev/reference/eslint-plugin-react-hooks
