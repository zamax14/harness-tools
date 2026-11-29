# Runtime validation with Zod 4 at boundaries

TypeScript types vanish at runtime. Anything that enters the process from outside is `unknown`
until a schema proves otherwise. Zod 4 is stable (import from `"zod"`); `zod/mini` is the
tree-shakable functional variant for bundle-sensitive frontends.

## Where to validate

| Boundary | Schema style | Notes |
|----------|--------------|-------|
| HTTP request body/query/params | `z.strictObject` for bodies, `z.coerce` for query strings | Reject unknown keys on writes so typos fail loudly. |
| Env vars | one `Env` schema parsed at startup | Crash on boot, not at first use. |
| Third-party API responses | `z.object` (strip unknown keys) | Be lenient on extra fields, strict on what you use. |
| JSON files, localStorage, URL state, postMessage | `safeParse` + fallback | Old/stale shapes are normal; recover. |
| Forms | same schema on client and server | Client validation is UX; server validation is security. |
| DB rows from a typed ORM (Prisma, Drizzle) | usually none | Already typed by the ORM; validate raw SQL results. |

Do not validate inside the core domain again and again - parse once at the edge, pass typed
values inward ("parse, don't validate").

## Basics

```ts
import { z } from "zod";

export const CreateUser = z.strictObject({
  email: z.email(),                       // v4: top-level string formats
  name: z.string().trim().min(1).max(100),
  age: z.int().min(13).optional(),
  role: z.enum(["admin", "member"]).default("member"),
  tags: z.array(z.string()).max(10).default([]),
});
export type CreateUser = z.infer<typeof CreateUser>;      // output type
export type CreateUserInput = z.input<typeof CreateUser>; // before defaults/transforms

const result = CreateUser.safeParse(body);
if (!result.success) {
  return problem(400, "Invalid body", z.flattenError(result.error).fieldErrors);
}
const user = result.data; // typed CreateUser
```

- `parse` throws `ZodError`; `safeParse` returns `{ success, data | error }`. Use `safeParse`
  at request boundaries (expected failure), `parse` for config at startup (failure = crash).
- Async refinements/transforms require `parseAsync`/`safeParseAsync`.

## Zod 4 changes that matter (vs v3 code you will see online)

| v3 | v4 |
|----|----|
| `z.string().email()`, `.uuid()`, `.url()`, `.datetime()` | `z.email()`, `z.uuid()`, `z.url()`, `z.iso.datetime()` (method forms deprecated) |
| `{ message: "..." }`, `required_error`, `invalid_type_error`, `errorMap` | single `error` param: `z.string({ error: "Required" })` or `error: (iss) => ...` |
| `.strict()`, `.passthrough()` | `z.strictObject({...})`, `z.looseObject({...})` |
| `err.flatten()`, `err.format()` | `z.flattenError(err)`, `z.treeifyError(err)`, `z.prettifyError(err)` |
| `z.record(valueSchema)` | `z.record(keySchema, valueSchema)` (two args required) |
| `.default(x)` applied to input | `.default(x)` short-circuits on `undefined` and must match the **output** type; `.prefault(x)` for the v3 behavior |
| `z.nativeEnum(E)` | `z.enum(E)` accepts enum-like objects |
| `.superRefine` | still works; `.check()` is the new low-level API |

New: `z.toJSONSchema(schema)` (emit JSON Schema for OpenAPI/LLM tools), `.meta({...})` and
registries for metadata, `z.stringbool()` for `"true"/"1"/"yes"` env flags, `z.templateLiteral`.

## Env vars

```ts
// src/env.ts - imported once at startup
import { z } from "zod";

const Env = z.object({
  NODE_ENV: z.enum(["development", "test", "production"]).default("development"),
  PORT: z.coerce.number().int().positive().default(3000),
  DATABASE_URL: z.url(),
  LOG_LEVEL: z.enum(["debug", "info", "warn", "error"]).default("info"),
  FEATURE_X: z.stringbool().default(false),
});

const parsed = Env.safeParse(process.env);
if (!parsed.success) {
  console.error(z.prettifyError(parsed.error));
  process.exit(1);
}
export const env = parsed.data;
```

Never read `process.env.X` elsewhere; import `env`. In frontends (Vite `import.meta.env`, Next
`NEXT_PUBLIC_*`) keep a separate client schema containing only public vars.

## Discriminated unions

```ts
const Event = z.discriminatedUnion("type", [
  z.object({ type: z.literal("click"), x: z.number(), y: z.number() }),
  z.object({ type: z.literal("key"), key: z.string() }),
]);
type Event = z.infer<typeof Event>; // proper TS discriminated union
```

`discriminatedUnion` gives better errors and faster parsing than `z.union` for tagged data.

## Brands, transforms, pipes

```ts
const UserId = z.string().regex(/^usr_[a-z0-9]{12}$/).brand<"UserId">();
type UserId = z.infer<typeof UserId>; // string & BRAND<"UserId">

// Transform changes the output type; keep transforms pure and cheap
const Money = z.string().regex(/^\d+\.\d{2}$/).transform((s) => Math.round(Number(s) * 100));

// Pipe: validate input, transform, validate the result
const PageSize = z.string().pipe(z.coerce.number().int().min(1).max(100));

// Cross-field rules
const Range = z.object({ from: z.iso.date(), to: z.iso.date() })
  .refine((r) => r.from <= r.to, { error: "from must be <= to", path: ["to"] });
```

## Query strings and coercion

```ts
const ListQuery = z.object({
  limit: z.coerce.number().int().min(1).max(100).default(20),
  cursor: z.string().optional(),
  sort: z.enum(["created_at", "-created_at"]).default("-created_at"),
});
const q = ListQuery.parse(Object.fromEntries(new URL(req.url).searchParams));
```

Pitfall: `z.coerce.boolean()` turns `"false"` into `true` (`Boolean("false")`). Use
`z.stringbool()` for booleans from strings.

## Third-party responses

```ts
const GithubUser = z.object({ id: z.number(), login: z.string(), name: z.string().nullable() });

async function fetchUser(login: string) {
  const res = await fetch(`https://api.github.com/users/${encodeURIComponent(login)}`);
  if (!res.ok) throw new HttpError(res.status, await res.text());
  return GithubUser.parse(await res.json()); // throws with a clear path if the API drifted
}
```

`z.object` strips unknown keys by default - correct for responses (you only keep what you
declared). Use `z.looseObject` if you must forward the rest.

## Errors for humans and APIs

```ts
const r = CreateUser.safeParse(input);
if (!r.success) {
  z.prettifyError(r.error);            // multi-line string for logs/CLI
  z.flattenError(r.error).fieldErrors; // { email?: string[]; name?: string[] } for forms
  z.treeifyError(r.error);             // nested structure for nested forms
  r.error.issues;                      // raw: [{ code, path, message, ... }] - map to RFC 9457 errors[]
}
```

Map issues to your API error shape (`api-design` skill: RFC 9457 with an `errors` array of
`{ pointer, detail }`). Never return raw `ZodError` objects to clients.

## Sharing schemas

- Put boundary schemas in one module per bounded context (`src/users/schemas.ts`) and export
  both schema and inferred type with the same name (value and type namespaces are separate).
- Share between client and server via a workspace package (`packages/contracts`) rather than
  copy-paste.
- Generate OpenAPI from schemas (`z.toJSONSchema`, or a library such as `zod-openapi`) or
  generate schemas from OpenAPI - pick one direction, never maintain both by hand.

## Performance and pitfalls

- Define schemas at module scope, not inside hot functions or React render.
- Deeply recursive schemas need `z.lazy` or getter syntax (`get children() { return z.array(Node) }`).
- `.optional()` yields `T | undefined` - interacts with `exactOptionalPropertyTypes`; use
  `.exactOptional()` if you need truly absent-only semantics.
- Do not use `z.any()`; `z.unknown()` then narrow, or `z.json()` for arbitrary JSON.

Sources:
- https://zod.dev/v4
- https://zod.dev/v4/changelog
- https://zod.dev/api
- https://zod.dev/error-formatting
- https://zod.dev/json-schema
