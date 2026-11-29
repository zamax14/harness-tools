# Error design in TypeScript (strict mode)

## 1. Throw `Error` objects, always with `cause` when wrapping

`catch (e)` gives `unknown` under `strict` (`useUnknownInCatchVariables`). Never assume it is
an `Error`; never throw strings or plain objects (no stack, no `instanceof`).

```ts
// BAD: string thrown, original error discarded
try {
  await db.order.findUniqueOrThrow({ where: { id } });
} catch {
  throw "order not found";
}

// GOOD: Error subclass, original attached as cause (ES2022, Node >= 16.9, all evergreen browsers)
try {
  await db.order.findUniqueOrThrow({ where: { id } });
} catch (err) {
  throw new OrderNotFoundError(id, { cause: err });
}
```

Set `"lib": ["ES2022"]` (or later) in `tsconfig.json` so `ErrorOptions` / `cause` is typed.

## 2. A small domain error hierarchy

```ts
// src/lib/errors.ts
export class AppError extends Error {
  readonly code: string = "app_error";
  constructor(message: string, readonly context: Record<string, unknown> = {}, options?: ErrorOptions) {
    super(message, options);
    this.name = new.target.name; // "OrderNotFoundError" in stack traces and logs
  }
}

export class NotFoundError extends AppError {
  override readonly code: string = "not_found";
}

export class ConflictError extends AppError {
  override readonly code: string = "conflict";
}

export class OrderNotFoundError extends NotFoundError {
  override readonly code = "order_not_found";
  constructor(orderId: string, options?: ErrorOptions) {
    super(`order ${orderId} not found`, { orderId }, options);
  }
}
```

Narrowing helper for `unknown`:

```ts
export function toError(value: unknown): Error {
  if (value instanceof Error) return value;
  return new Error(typeof value === "string" ? value : JSON.stringify(value));
}
```

Pitfall: `instanceof` fails across realms (iframes, duplicated package copies in a monorepo).
For errors that cross package boundaries, also check a discriminant: `err.code === "order_not_found"`.

## 3. Result unions for expected outcomes

Use a discriminated union when the caller must handle the failure inline (form parsing,
lookup misses, user-facing validation). The compiler enforces the check.

```ts
export type Result<T, E = string> =
  | { ok: true; value: T }
  | { ok: false; error: E };

export function parseQty(raw: string): Result<number> {
  const n = Number(raw);
  if (!Number.isInteger(n) || n <= 0) return { ok: false, error: `invalid quantity: ${raw}` };
  return { ok: true, value: n };
}

const r = parseQty(input);
if (!r.ok) {
  setError(r.error);
  return;
}
addToCart(r.value); // r.value is number here
```

Do not wrap every function in `Result` "for safety": I/O failures, bugs, and broken invariants
stay as throws and are handled at the boundary. Do not add a Result library unless the codebase
already uses one; the 3-line union above is enough.

Exhaustive handling of error codes:

```ts
type ApiErrorCode = "not_found" | "conflict" | "invalid_input";

function message(code: ApiErrorCode): string {
  switch (code) {
    case "not_found": return "We couldn't find that.";
    case "conflict": return "Someone else changed this. Reload and try again.";
    case "invalid_input": return "Check the highlighted fields.";
    default: {
      const _exhaustive: never = code; // compile error when a new code is added
      return _exhaustive;
    }
  }
}
```

## 4. zod at the edges (zod 4)

Parse everything that comes from outside the type system: HTTP responses, `localStorage`,
URL params, env vars, form data, `JSON.parse`. Use `safeParse` where failure is expected,
`parse` where failure is a bug you want thrown.

```ts
import { z } from "zod";

const Order = z.object({
  id: z.string(),
  email: z.email(),           // zod 4 top-level format; z.string().email() is deprecated
  totalCents: z.int().nonnegative(),
});
type Order = z.infer<typeof Order>;

// BAD: a cast is a lie the compiler believes
const order = (await res.json()) as Order;

// GOOD
const parsed = Order.safeParse(await res.json());
if (!parsed.success) {
  throw new AppError("orders api returned an unexpected shape", {
    issues: z.prettifyError(parsed.error),
  });
}
const order = parsed.data;
```

Env vars: parse once at startup and crash fast:

```ts
const Env = z.object({
  DATABASE_URL: z.url(),
  LOG_LEVEL: z.enum(["debug", "info", "warn", "error"]).default("info"),
});
export const env = Env.parse(process.env); // throws with all issues at boot, not at first use
```

Custom messages use the unified `error` param in zod 4 (`{ error: "Too short" }`); `message`
still works but is deprecated.

## 5. Async pitfalls

```ts
// BAD: floating promise; rejection becomes an unhandledRejection (crashes Node by default)
saveDraft(doc);

// GOOD: await it, or explicitly handle and mark intent
await saveDraft(doc);
void saveDraft(doc).catch((err) => log.warn({ err }, "draft.save_failed"));
```

Enable `@typescript-eslint/no-floating-promises` and `@typescript-eslint/no-misused-promises`.

`Promise.all` rejects on the first failure and leaves the others running; use
`Promise.allSettled` when you need every outcome:

```ts
const results = await Promise.allSettled(ids.map(refresh));
const failed = results.filter((r): r is PromiseRejectedResult => r.status === "rejected");
if (failed.length) log.warn({ count: failed.length }, "refresh.partial_failure");
```

`AggregateError` is the standard way to throw several errors at once
(`throw new AggregateError(errors, "batch rejected")`).

## 6. React error boundaries (React 19)

An error boundary catches errors thrown during render, in lifecycle methods, and in
constructors of its subtree. It does **not** catch errors in event handlers, in async code
(`setTimeout`, promises), or in the boundary itself. Use `react-error-boundary` instead of
writing a class component:

```tsx
import { ErrorBoundary, type FallbackProps } from "react-error-boundary";

function Fallback({ error, resetErrorBoundary }: FallbackProps) {
  return (
    <div role="alert">
      <p>Something went wrong.</p>
      <button onClick={resetErrorBoundary}>Try again</button>
    </div>
  );
}

export function OrdersPanel() {
  return (
    <ErrorBoundary
      FallbackComponent={Fallback}
      onError={(error, info) => reportError(error, info.componentStack)}
    >
      <OrdersTable />
    </ErrorBoundary>
  );
}
```

Placement: one boundary per independently useful region (panel, route), plus a root one.
A single root boundary turns any widget bug into a blank page.

React 19 root options report errors centrally:

```tsx
createRoot(container, {
  onUncaughtError: (error, info) => reportError(error, info.componentStack),
  onCaughtError: (error, info) => reportError(error, info.componentStack),
});
```

Event-handler errors: catch them in the handler and set state, or rethrow into render with
`showBoundary` from `useErrorBoundary()`.

Next.js App Router: `error.tsx` in a route segment is that segment's error boundary (must be a
Client Component); `global-error.tsx` covers the root layout. In server code, errors with
messages are replaced by a generic message plus a `digest` in production; log the real error
server-side and correlate by digest.

## 7. TanStack Query errors (v5)

- `queryFn` must throw on failure. `fetch` does not reject on 4xx/5xx; check `res.ok`.
- Default `retry: 3` for queries; disable retry for 4xx so a 404 does not take 7 seconds.
- Use `throwOnError` to route errors to the nearest error boundary instead of rendering
  `isError` branches everywhere.

```ts
import { QueryClient, QueryCache } from "@tanstack/react-query";

class HttpError extends Error {
  constructor(readonly status: number, message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "HttpError";
  }
}

async function getJson<T>(url: string, schema: z.ZodType<T>, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, { signal });
  if (!res.ok) throw new HttpError(res.status, `${res.status} ${url}`);
  return schema.parse(await res.json());
}

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (failureCount, error) =>
        !(error instanceof HttpError && error.status < 500) && failureCount < 3,
      throwOnError: (error) => !(error instanceof HttpError && error.status === 404),
    },
  },
  queryCache: new QueryCache({
    onError: (error, query) => reportError(error, { queryKey: query.queryKey }),
  }),
});

// usage: signal from TanStack Query cancels the request when the query is abandoned
useQuery({ queryKey: ["order", id], queryFn: ({ signal }) => getJson(`/api/orders/${id}`, Order, signal) });
```

Mutations: show the error near the action (`mutation.error`) and do not auto-retry
non-idempotent mutations (default `retry: 0` for mutations — keep it).

## Checklist

- [ ] No `throw "string"` or `throw { ... }`; wrapping always passes `{ cause }`.
- [ ] `catch (err)` treats `err` as `unknown` and narrows.
- [ ] Every `res.json()` from outside goes through a zod schema, never `as T`.
- [ ] Env parsed once at startup.
- [ ] `no-floating-promises` lint on.
- [ ] Error boundaries per region; root `onUncaughtError` reports.
- [ ] TanStack Query: `queryFn` throws on `!res.ok`; no retry on 4xx.

Sources:
- https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Error/cause
- https://www.typescriptlang.org/tsconfig/#useUnknownInCatchVariables
- https://zod.dev/v4
- https://zod.dev/basics
- https://react.dev/reference/react/Component#catching-rendering-errors-with-an-error-boundary
- https://react.dev/reference/react-dom/client/createRoot#parameters
- https://github.com/bvaughn/react-error-boundary
- https://nextjs.org/docs/app/getting-started/error-handling
- https://tanstack.com/query/latest/docs/framework/react/guides/query-retries
- https://tanstack.com/query/latest/docs/framework/react/reference/useQuery
- https://typescript-eslint.io/rules/no-floating-promises/
