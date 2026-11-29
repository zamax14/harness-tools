# Error handling

TypeScript does not type what a function throws. Make expected failures visible in return
types; reserve exceptions for bugs and conditions the immediate caller cannot handle.

## Decide: throw or return

| Situation | Do | Example |
|-----------|----|---------|
| Caller is expected to branch on the failure | return `Result<T, E>` | user not found, validation failed, payment declined |
| Bug / broken invariant | `throw new Error` (let it crash or reach the top-level handler) | unreachable switch branch, null where impossible |
| Infrastructure failure the caller cannot fix locally | throw a typed `Error` subclass, catch at the boundary | DB down, network timeout |
| Framework expects throws (Next.js `notFound()`, `redirect()`, HTTP framework error middleware) | follow the framework | - |
| Startup config invalid | throw/exit immediately | missing env var |

Do not mix styles within a module's public API: either a function returns `Result` or it throws
for that failure class.

## Never throw non-Errors

```ts
// Bad: no stack trace, `instanceof Error` checks fail, loggers print [object Object]
throw "user not found";
throw { code: 404 };

// Good
throw new NotFoundError("user", id);
```

Lint: `@typescript-eslint/only-throw-error`, `prefer-promise-reject-errors` (Biome:
`useThrowOnlyError`).

## Custom error classes

```ts
export class AppError extends Error {
  // ES2022 `cause` keeps the original error chain
  constructor(message: string, options?: { cause?: unknown }) {
    super(message, options);
    this.name = new.target.name; // "NotFoundError", not "Error"
  }
}

export class NotFoundError extends AppError {
  readonly kind = "not_found" as const;
  constructor(readonly entity: string, readonly id: string) {
    super(`${entity} ${id} not found`);
  }
}

export class UpstreamError extends AppError {
  readonly kind = "upstream" as const;
  constructor(readonly service: string, readonly status: number, options?: { cause?: unknown }) {
    super(`${service} responded ${status}`, options);
  }
}
```

Note: parameter properties (`constructor(readonly id: string)`) are not erasable syntax. If you
run `.ts` directly in Node with `erasableSyntaxOnly`, declare fields explicitly instead.

Wrap, don't swallow:

```ts
try {
  await db.insert(order);
} catch (e) {
  throw new AppError("failed to persist order", { cause: e }); // keeps root cause for logs
}
```

## Result type (no dependency)

```ts
export type Result<T, E = Error> =
  | { ok: true; value: T }
  | { ok: false; error: E };

export const ok = <T>(value: T): Result<T, never> => ({ ok: true, value });
export const err = <E>(error: E): Result<never, E> => ({ ok: false, error });
```

Use a discriminated union of error variants for `E`, not strings:

```ts
type RegisterError =
  | { kind: "email_taken" }
  | { kind: "weak_password"; reasons: string[] }
  | { kind: "invalid_input"; issues: z.core.$ZodIssue[] };

async function register(input: unknown): Promise<Result<User, RegisterError>> {
  const parsed = RegisterInput.safeParse(input);
  if (!parsed.success) return err({ kind: "invalid_input", issues: parsed.error.issues });

  if (await users.existsByEmail(parsed.data.email)) return err({ kind: "email_taken" });

  const weak = checkPassword(parsed.data.password);
  if (weak.length) return err({ kind: "weak_password", reasons: weak });

  return ok(await users.create(parsed.data)); // DB failure still throws -> 500
}

// Caller must handle each case; adding a variant breaks the switch
const r = await register(body);
if (!r.ok) {
  switch (r.error.kind) {
    case "email_taken":    return problem(409, "Email already registered");
    case "weak_password":  return problem(422, "Weak password", { reasons: r.error.reasons });
    case "invalid_input":  return problem(400, "Invalid input", { errors: r.error.issues });
    default:               return assertNever(r.error);
  }
}
return json(201, r.value);
```

Libraries: `neverthrow` (chainable `Result`/`ResultAsync`) or Effect (full effect system) are
fine when the team already uses them. Do not adopt Effect just for error handling - it is a
paradigm, not a utility.

## Catching

```ts
try {
  await risky();
} catch (e) {
  // e is unknown under strict
  if (e instanceof NotFoundError) return null;
  throw e; // rethrow what you don't handle
}
```

Rules:
- Catch only what you can handle; rethrow the rest. An empty `catch {}` needs a comment saying why.
- Do not `catch` just to `console.log` and continue - that turns a crash into corrupted state.
- Narrow with `instanceof` or a `kind` discriminant, not by matching `e.message` strings.
- Errors crossing realms (workers, iframes, some test runners) may fail `instanceof`; prefer
  `kind`/`name` checks for errors serialized across boundaries.

## Async pitfalls

```ts
// Bad: floating promise - rejection becomes an unhandledRejection (process crash in Node)
saveAudit(event);

// Good
await saveAudit(event);
// or deliberately fire-and-forget, with handling
void saveAudit(event).catch((e) => logger.warn({ err: e }, "audit failed"));

// Bad: forEach ignores returned promises
items.forEach(async (i) => await process(i));

// Good: sequential
for (const i of items) await process(i);
// Good: parallel, fail fast
await Promise.all(items.map(process));
// Good: parallel, collect all outcomes
const results = await Promise.allSettled(items.map(process));
```

- Enable `@typescript-eslint/no-floating-promises` and `no-misused-promises` (Biome:
  `noFloatingPromises`, type-aware).
- Use `AbortSignal` for cancellation and timeouts: `fetch(url, { signal: AbortSignal.timeout(5000) })`.
  Combine signals with `AbortSignal.any([a, b])`.
- Register top-level handlers once in servers: `process.on("unhandledRejection", ...)` logs and
  exits; do not keep serving after unknown state.

## `using` for cleanup (explicit resource management)

TS 5.2+ supports `using`/`await using` with `Symbol.dispose`/`Symbol.asyncDispose`
(Node 24 provides the symbols natively):

```ts
async function withTx() {
  await using tx = await db.begin(); // tx[Symbol.asyncDispose] rolls back if not committed
  await tx.insert(row);
  await tx.commit();
} // disposal runs even if insert throws
```

Prefer it over hand-written `try/finally` for locks, temp files, transactions when the library
supports disposables.

## Boundary handler

Map errors to responses in exactly one place (HTTP middleware, server action wrapper, CLI main):

```ts
export function toProblem(e: unknown): { status: number; body: ProblemDetails } {
  if (e instanceof NotFoundError) return { status: 404, body: { title: e.message, type: "about:blank" } };
  if (e instanceof UpstreamError) return { status: 502, body: { title: "Upstream failure", type: "about:blank" } };
  logger.error({ err: e }, "unhandled");
  return { status: 500, body: { title: "Internal Server Error", type: "about:blank" } }; // no stack to clients
}
```

## Checklist

- [ ] Only `Error` subclasses are thrown; subclasses set `name`; wrapping uses `cause`.
- [ ] Expected failures appear in return types as `Result` with discriminated error variants.
- [ ] No floating promises; `forEach(async ...)` absent.
- [ ] `catch` blocks narrow and rethrow unknown errors.
- [ ] One boundary maps errors to user-facing output; internals (stack, SQL) never leak.

Sources:
- https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Error/cause
- https://www.typescriptlang.org/docs/handbook/release-notes/typescript-5-2.html
- https://typescript-eslint.io/rules/no-floating-promises/
- https://typescript-eslint.io/rules/only-throw-error/
- https://nodejs.org/api/process.html#event-unhandledrejection
- https://github.com/supermacro/neverthrow
