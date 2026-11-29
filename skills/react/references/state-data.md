# State management and server data

Climb this ladder and stop at the first rung that works:

1. **Derive it** during render from props/state you already have.
2. **Local state** (`useState`/`useReducer`) in the component that uses it.
3. **Lift state up** to the closest common parent; pass props (2-3 levels of props is fine).
4. **Composition** - pass components as `children` instead of threading props through layers.
5. **URL** for state that should survive reload/sharing (filters, sort, tab, page).
6. **Context** for app-wide values that change rarely.
7. **Zustand** for app-wide client state that changes often or has many consumers.

Server data is a separate axis: Server Components, or TanStack Query on the client. Never store
server data in Context/Zustand by hand.

## Context

```tsx
"use client";
import { createContext, use, useMemo, useState } from "react";

type Theme = "light" | "dark";
const ThemeContext = createContext<{ theme: Theme; setTheme: (t: Theme) => void } | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setTheme] = useState<Theme>("light");
  const value = useMemo(() => ({ theme, setTheme }), [theme]); // compiler makes this automatic
  return <ThemeContext value={value}>{children}</ThemeContext>;   // React 19: no .Provider
}

export function useTheme() {
  const ctx = use(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used inside <ThemeProvider>");
  return ctx;
}
```

Pitfalls:
- Every consumer re-renders when the value identity changes. Memoize the value; split
  frequently-changing values (e.g. `cursor`) from stable ones (`dispatch`) into separate contexts.
- Context is dependency injection, not a store. A high-frequency global (editor state, canvas,
  realtime counters) in Context re-renders the world - use Zustand.
- Default `null` + throwing hook catches missing providers instead of silently using defaults.

## Zustand v5

```ts
// stores/cart.ts
import { create } from "zustand";
import { persist } from "zustand/middleware";

type CartItem = { id: string; qty: number };
type CartState = {
  items: CartItem[];
  add: (id: string) => void;
  remove: (id: string) => void;
  clear: () => void;
};

export const useCart = create<CartState>()(
  persist(
    (set) => ({
      items: [],
      add: (id) =>
        set((s) => {
          const found = s.items.find((i) => i.id === id);
          return {
            items: found
              ? s.items.map((i) => (i.id === id ? { ...i, qty: i.qty + 1 } : i))
              : [...s.items, { id, qty: 1 }],
          };
        }),
      remove: (id) => set((s) => ({ items: s.items.filter((i) => i.id !== id) })),
      clear: () => set({ items: [] }),
    }),
    { name: "cart", version: 1 },
  ),
);
```

```tsx
import { useShallow } from "zustand/react/shallow";

// Good: select the minimum; component re-renders only when this value changes
const count = useCart((s) => s.items.length);
const add = useCart((s) => s.add);

// Selecting several values: wrap with useShallow (v5 loops "Maximum update depth" otherwise)
const { items, remove } = useCart(useShallow((s) => ({ items: s.items, remove: s.remove })));

// Bad: subscribes to the whole store, re-renders on any change
const state = useCart();
```

Rules:
- Keep actions inside the store; components call `add(id)`, not `setState` with logic.
- Selectors must return stable references: do not `.filter()`/`.map()` inside a selector
  without `useShallow` - derive in the component (or memoize) instead.
- `persist` + SSR: hydration mismatch risk - render persisted values only after mount or use
  `skipHydration` and `persist.rehydrate()`.
- In Next.js, a module-level store is shared across requests on the server. For per-request
  state, create the store in a provider (`createStore` + context); never put user data in a
  module-level store that renders on the server.
- Use `zustand/vanilla` `createStore` for stores accessed outside React.

## URL state

Filters, pagination, selected tab, search query belong in the URL so back/forward, reload and
sharing work. In Next.js read `searchParams` in Server Components; on the client use
`useSearchParams` + `router.replace`, or `nuqs` for typed, parsed search params.

## TanStack Query v5 (client-side server state)

Use it when the client fetches data (SPA, client-heavy Next pages, polling, infinite scroll,
optimistic mutations). It caches by key, dedupes, retries, refetches on focus/reconnect, and
handles races.

```tsx
// providers.tsx
"use client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";

export function Providers({ children }: { children: React.ReactNode }) {
  // one client per browser session; useState prevents sharing between SSR requests
  const [client] = useState(() => new QueryClient({
    defaultOptions: { queries: { staleTime: 60_000 } }, // >0 avoids instant refetch after SSR
  }));
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
```

```ts
// features/todos/queries.ts - colocate keys + fetchers with queryOptions
import { queryOptions, useMutation, useQueryClient } from "@tanstack/react-query";

export const todoKeys = {
  all: ["todos"] as const,
  list: (filter: string) => [...todoKeys.all, "list", filter] as const,
  detail: (id: string) => [...todoKeys.all, "detail", id] as const,
};

export const todosQuery = (filter: string) =>
  queryOptions({
    queryKey: todoKeys.list(filter),
    queryFn: async ({ signal }) => {
      const res = await fetch(`/api/todos?filter=${encodeURIComponent(filter)}`, { signal });
      if (!res.ok) throw new Error(`GET /api/todos ${res.status}`);
      return TodoList.parse(await res.json()); // validate with Zod
    },
  });

export function useAddTodo() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (title: string) => postJson("/api/todos", { title }),
    onSettled: () => qc.invalidateQueries({ queryKey: todoKeys.all }),
  });
}
```

```tsx
const { data, isPending, isError, error } = useQuery(todosQuery(filter));
if (isPending) return <Spinner />;
if (isError) return <ErrorMessage error={error} />;
return <TodoList todos={data} />;

// Suspense variant: data is always defined
const { data } = useSuspenseQuery(todosQuery(filter));
```

Rules:
- Query keys are arrays that include every variable the `queryFn` uses (the ESLint plugin
  `@tanstack/eslint-plugin-query` checks this).
- Define options once with `queryOptions()` and reuse for `useQuery`, `prefetchQuery`,
  `getQueryData` - keeps types and keys in sync.
- `queryFn` must throw on HTTP errors (`fetch` does not throw on 4xx/5xx).
- v5 names: `isPending` (no data yet), `gcTime` (was `cacheTime`), `placeholderData:
  keepPreviousData` (was `keepPreviousData: true`), single object signature only.
- Do not copy query data into `useState` or a store; read it from the hook. Derive with `select`.
- Optimistic updates: either `onMutate` + `setQueryData` + rollback in `onError`, or the simpler
  "render `mutation.variables` while `isPending`" pattern.
- With Next.js App Router: prefer Server Components for initial reads; use Query for client
  interactions. To combine, prefetch on the server and pass `dehydrate(queryClient)` to a
  `<HydrationBoundary>`.

## Picking a server-data approach

| App | Reads | Writes |
|-----|-------|--------|
| Next.js App Router | Server Components (+ `use cache`) | Server Actions + `updateTag` |
| Next.js with heavy client interactivity (infinite scroll, polling) | server prefetch + TanStack Query | `useMutation` -> route handlers or actions |
| Vite SPA | TanStack Query (+ TanStack Router loaders) | `useMutation` |
| Astro | frontmatter fetch at build/request time | Astro Actions or API endpoints |

Checklist:
- [ ] No server data duplicated into client stores.
- [ ] Context values memoized; hot values not in Context.
- [ ] Zustand selectors minimal; multi-value selectors use `useShallow`.
- [ ] Query keys complete; `queryFn` throws on non-2xx and validates the payload.
- [ ] Shareable UI state lives in the URL.

Sources:
- https://react.dev/learn/managing-state
- https://react.dev/learn/passing-data-deeply-with-context
- https://zustand.docs.pmnd.rs/reference/migrations/migrating-to-v5
- https://zustand.docs.pmnd.rs/reference/hooks/use-shallow
- https://zustand.docs.pmnd.rs/guides/nextjs
- https://tanstack.com/query/latest/docs/framework/react/overview
- https://tanstack.com/query/latest/docs/framework/react/guides/query-options
- https://tanstack.com/query/latest/docs/framework/react/guides/migrating-to-v5
- https://tanstack.com/query/latest/docs/framework/react/guides/advanced-ssr
