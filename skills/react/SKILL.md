---
description: React 19 practice - hooks and effects, derived state, Actions/useActionState/useOptimistic/use, Server vs Client Components, React Compiler, state (Zustand, TanStack Query), forms, Next.js 16 App Router, Astro islands, Tailwind v4, a11y, performance. Use when writing, reviewing or debugging React, Next.js, Astro or Tailwind code.
---

# React

Baseline (late 2026): React 19.2 (`<Activity>`, `useEffectEvent`), React Compiler 1.0,
Next.js 16 (Cache Components, `proxy.ts`, Turbopack default), Astro 6, Tailwind CSS 4.x,
TanStack Query v5, Zustand v5, Zod 4. TypeScript rules come from the `typescript` skill.

## Core rules

- Call hooks only at the top level of components/custom hooks - never in conditions, loops, or
  after an early return. (`use()` is the one exception: it may be called conditionally.)
- Render must be pure: no mutation of props/state/globals, no fetches, no subscriptions,
  no `Math.random()`/`Date.now()` that changes output. Side effects go in event handlers or Effects.
- Use `useEffect` only to synchronize with an external system (DOM API, subscription, socket,
  non-React widget, timer). Never use it to derive state, react to a prop change, or handle a
  user event - compute during render or do it in the handler.
- Do not mirror props or other state into state. Derive values during render; if expensive,
  let React Compiler (or `useMemo`) memoize.
- Reset a subtree's state by changing its `key`, not with an Effect.
- Keys are stable, unique IDs from the data. Never array index for lists that reorder/insert/
  delete; never `Math.random()`.
- Fetch data on the server (Server Components, loaders) or with TanStack Query on the client.
  Never hand-roll `useEffect` + `fetch` + `useState` for server data - it races, lacks caching,
  and double-fires in Strict Mode.
- Keep state as local as possible; lift only to the closest common parent. Server data is not
  client state - do not copy query results into Zustand/Context.
- Mutations: React 19 Actions (`<form action>`, `useActionState`, `useOptimistic`) or TanStack
  Query `useMutation`. Always validate on the server with the same Zod schema.
- Default to Server Components in Next.js; add `"use client"` only at the leaf that needs state,
  effects, event handlers or browser APIs. Never import server-only code (DB, secrets) into a
  Client Component - mark such modules with `import "server-only"`.
- Enable React Compiler for new projects and drop manual `useMemo`/`useCallback`/`memo`.
  Without the compiler, add memoization only when a profiler shows a problem.
- Accessibility is not optional: semantic elements first (`<button>`, `<a href>`, `<label>`,
  `<dialog>`), every input labeled, focus visible, keyboard operable, alt text on images.
- Props API: accept `children`/slots over config props; spread rest props onto the root DOM
  element; `ref` is a regular prop in React 19 (no `forwardRef`).

## Decision tables

| State kind | Use |
|------------|-----|
| UI state for one component | `useState` / `useReducer` |
| Shared by a few nearby components | lift state up, pass props |
| App-wide, rarely changing (theme, auth user, locale) | Context |
| App-wide client state, frequent updates, many consumers | Zustand (selectors) |
| Server data (fetch, cache, refetch, mutate) | Server Components; client: TanStack Query |
| URL-shareable (filters, tabs, pagination) | search params (`nuqs` or router) |
| Form state | native form + Actions; complex/dynamic forms: react-hook-form + Zod |

| Rendering choice | Use |
|------------------|-----|
| Content site, mostly static, sprinkles of interactivity | Astro 6 + islands |
| Full-stack app, SEO, server data, auth | Next.js 16 App Router |
| SPA behind login, no SEO, separate API | Vite + React (+ TanStack Router/Query) |

| Effect smell | Replace with |
|--------------|--------------|
| `useEffect(() => setX(f(props)), [props])` | `const x = f(props)` during render |
| Effect that runs on a button's result | logic in the event handler |
| Effect resetting state when an id changes | `<Child key={id} />` |
| Effect fetching data | Server Component / TanStack Query / `use(promise)` |
| Effect notifying parent of state change | call parent callback in the same handler |
| Effect reading latest props in a subscription callback | `useEffectEvent` |

## References

- `${CLAUDE_SKILL_DIR}/references/hooks-effects.md` - read when writing effects, custom hooks, derived state, keys, or debugging re-render/stale-closure bugs.
- `${CLAUDE_SKILL_DIR}/references/actions-forms.md` - read when building forms or mutations: Actions, useActionState, useOptimistic, useFormStatus, use(), react-hook-form + Zod.
- `${CLAUDE_SKILL_DIR}/references/server-components-nextjs.md` - read for Server vs Client Components and Next.js 16 App Router: server actions, Cache Components/`use cache`, route handlers, proxy.
- `${CLAUDE_SKILL_DIR}/references/state-data.md` - read when choosing or implementing Context, Zustand, or TanStack Query.
- `${CLAUDE_SKILL_DIR}/references/components-a11y-performance.md` - read when designing component APIs, checking accessibility, enabling React Compiler, or optimizing renders.
- `${CLAUDE_SKILL_DIR}/references/tailwind-v4.md` - read when setting up or writing Tailwind v4 (CSS-first `@theme`, dark mode, migration from v3).
- `${CLAUDE_SKILL_DIR}/references/astro.md` - read when working in an Astro project: islands, client directives, server islands, content collections.

## Related skills

- `typescript` - tsconfig, Zod, error handling, tooling.
- `api-design` - designing the HTTP APIs the frontend consumes.
- `testing` - Vitest + Testing Library + Playwright; test behavior, not implementation.
