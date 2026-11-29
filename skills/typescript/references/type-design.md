# Type design

Goal: make illegal states unrepresentable, keep literal information, and let the compiler prove
exhaustiveness. Types are derived from one source of truth (a schema, a `const` object, a
function) rather than written twice.

## Discriminated unions instead of optional-field bags

```ts
// Bad: 2^3 combinations, most of them invalid (data + error? loading + data?)
interface RequestState<T> {
  loading?: boolean;
  data?: T;
  error?: Error;
}

// Good: exactly the valid states
type RequestState<T> =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "success"; data: T }
  | { status: "error"; error: Error };

function render(s: RequestState<User>): string {
  switch (s.status) {
    case "idle":    return "";
    case "loading": return "Loading...";
    case "success": return s.data.name;     // data is narrowed here
    case "error":   return s.error.message;
    default:        return assertNever(s);  // adding a variant breaks the build here
  }
}

export function assertNever(x: never): never {
  throw new Error(`Unhandled variant: ${JSON.stringify(x)}`);
}
```

Rules:
- The discriminant is a literal-typed property (`status`, `kind`, `type`) present on every member.
- Narrow on `s.status` directly. Destructured narrowing (`const { status, data } = s`) works only
  for `const` bindings that are never reassigned; it is easy to break silently.
- Prefer `switch` + `assertNever` over `if` chains for unions with 3+ members.

## Branded (nominal) types

Structural typing makes all `string`s interchangeable. Brand values that must not mix.

```ts
declare const brand: unique symbol;
export type Brand<T, B extends string> = T & { readonly [brand]: B };

export type UserId = Brand<string, "UserId">;
export type OrderId = Brand<string, "OrderId">;
export type Cents = Brand<number, "Cents">;

// The only way to create one is through a validating constructor
export function toUserId(raw: string): UserId {
  if (!/^usr_[a-z0-9]{12}$/.test(raw)) throw new Error(`invalid UserId: ${raw}`);
  return raw as UserId; // the single sanctioned cast
}

function getOrder(id: OrderId) { /* ... */ }
const u = toUserId("usr_abcdefabcdef");
getOrder(u); // error: UserId is not assignable to OrderId
```

With Zod, use `.brand<"UserId">()` so parsing produces the branded type directly (see
`validation-zod.md`). Brand money as integer minor units (`Cents`), never floats.

## `satisfies` vs annotation vs `as`

```ts
type Route = { path: string; auth: boolean };

// Annotation widens: keys become string, you lose autocompletion of "home" | "admin"
const routes1: Record<string, Route> = { home: { path: "/", auth: false } };
routes1.typo; // no error

// satisfies checks the shape AND keeps the literal keys
const routes = {
  home:  { path: "/", auth: false },
  admin: { path: "/admin", auth: true },
} satisfies Record<string, Route>;
routes.admin.path; // ok
routes.typo;       // error

// `as` silences the checker - only for narrowing you have proven
const el = document.getElementById("root") as HTMLDivElement; // acceptable if you own the HTML
const cfg = JSON.parse(text) as Config; // BAD: unchecked external data -> use Zod
```

Combine for immutable lookup tables: `{ ... } as const satisfies Record<string, Route>`.

## `as const` objects instead of `enum`

```ts
// Bad: emits runtime code, numeric enums accept any number, breaks erasableSyntaxOnly
enum Role { Admin, User }
const r: Role = 42; // allowed for numeric enums

// Good
export const Role = { Admin: "admin", User: "user" } as const;
export type Role = (typeof Role)[keyof typeof Role]; // "admin" | "user"

const roles = Object.values(Role); // runtime list for validation: z.enum(roles)
```

For plain unions without a runtime object: `const ROLES = ["admin", "user"] as const;
type Role = (typeof ROLES)[number];`.

## `unknown`, not `any`

```ts
// Bad: any disables checking and spreads (return values of any-typed calls are any)
function parse(input: any) { return input.user.id; }

// Good: unknown forces narrowing
function getId(input: unknown): string {
  if (typeof input === "object" && input !== null && "id" in input && typeof input.id === "string") {
    return input.id;
  }
  throw new TypeError("missing id");
}
```

- `catch (e)` is `unknown` under `strict` (`useUnknownInCatchVariables`). Narrow with
  `e instanceof Error`.
- Ban `any` with lint (`@typescript-eslint/no-explicit-any`, `no-unsafe-*` rules; Biome
  `noExplicitAny`). Allow-list generated code only.
- `{}` means "any non-nullish value", not "empty object". Use `Record<string, never>` for empty
  objects and `object` for non-primitive.

## Type guards and assertion functions

```ts
function isDefined<T>(x: T | null | undefined): x is T {
  return x != null;
}
const ids = maybeIds.filter(isDefined); // string[]
// TS 5.5+ infers this predicate for simple arrow functions: .filter((x) => x != null)

function assert(cond: unknown, msg: string): asserts cond {
  if (!cond) throw new Error(msg);
}
```

A wrong type guard is as unsafe as `as`. Keep guards tiny and tested, or derive them from a schema
(`schema.safeParse(x).success`).

## Generics: constrain, infer, don't over-parameterize

```ts
// Bad: T unused in a meaningful way - just use the concrete type
function len<T extends string>(s: T): number { return s.length; }

// Good: T links input and output
function first<T>(xs: readonly T[]): T | undefined { return xs[0]; }

// Constraint + keyof: typed property access
function pluck<T, K extends keyof T>(items: readonly T[], key: K): T[K][] {
  return items.map((i) => i[key]);
}

// const type parameter (TS 5.0+): infer literals without callers writing `as const`
function defineRoutes<const T extends readonly string[]>(routes: T): T { return routes; }
const r = defineRoutes(["/", "/about"]); // readonly ["/", "/about"]

// NoInfer (TS 5.4+): stop a parameter from widening the inferred type
function createFSM<S extends string>(initial: NoInfer<S>, states: S[]) {}
createFSM("idel", ["idle", "busy"]); // error on the typo instead of widening S
```

Rules: a type parameter should appear at least twice (input and output, or two inputs);
otherwise replace it with its constraint. Prefer `readonly T[]` for inputs you do not mutate.

## Utility types worth knowing

| Type | Use |
|------|-----|
| `Partial<T>`, `Required<T>`, `Readonly<T>` | PATCH payloads, defaults, immutable views |
| `Pick<T, K>`, `Omit<T, K>` | Derive DTOs; note `Omit` does not check `K` exists - prefer `Pick` |
| `Record<K, V>` | Maps with known key unions (`Record<Role, Permission[]>` forces all keys) |
| `ReturnType<F>`, `Parameters<F>`, `Awaited<T>` | Derive from functions you don't own |
| `Extract<U, M>`, `Exclude<U, M>` | Filter union members: `Extract<Event, { type: "click" }>` |
| `NonNullable<T>` | Strip `null \| undefined` |
| `NoInfer<T>` | Block inference from a position |

## Mapped and conditional types (use sparingly)

```ts
// Mapped type with key remapping: event handler names from event map
type Events = { click: MouseEvent; keydown: KeyboardEvent };
type Handlers = { [K in keyof Events as `on${Capitalize<K>}`]: (e: Events[K]) => void };
// { onClick: (e: MouseEvent) => void; onKeydown: (e: KeyboardEvent) => void }

// Conditional with infer
type ElementOf<T> = T extends readonly (infer U)[] ? U : never;

// Distributive conditional: applies per union member
type ToArray<T> = T extends unknown ? T[] : never;  // ToArray<A | B> = A[] | B[]
type ToArrayNonDist<T> = [T] extends [unknown] ? T[] : never; // (A | B)[]

// Deep readonly - fine for config; avoid on huge types (slow checking)
type DeepReadonly<T> = { readonly [K in keyof T]: T[K] extends object ? DeepReadonly<T[K]> : T[K] };
```

Pitfalls: type-level programming that needs comments to read is a maintenance cost. If a
conditional type exceeds ~5 lines, write simpler concrete types or generate them from a schema.
Deep recursive types slow the checker (and IDE) for every consumer.

## Object types: practical rules

- Use `readonly` on properties and `ReadonlyArray`/`readonly T[]` for data that flows through
  pure functions.
- Optional (`a?: T`) means "may be absent". If `null` is a meaningful value (DB nullable column),
  type it `a: T | null` - do not conflate.
- Avoid index signatures for known shapes; with `noPropertyAccessFromIndexSignature` they are
  awkward on purpose.
- Function overloads: prefer a union parameter or generics; use overloads only when the return
  type depends on the argument type in a way generics cannot express.
- `Date` objects do not survive JSON. At boundaries model as ISO `string` and parse
  (`z.iso.datetime()` then `new Date()` or Temporal).

## Template literal types

```ts
type HttpMethod = "GET" | "POST";
type Endpoint = `/${string}`;
type RouteKey = `${HttpMethod} ${Endpoint}`; // "GET /users" ok, "get /users" error
```

Useful for keys, CSS units, event names. Do not use them to parse arbitrary strings at the type
level.

## Anti-pattern checklist

- [ ] No `any`, no `as` on external data, no `!` without an adjacent check.
- [ ] No `enum`, no `namespace`, no `Function`/`Object`/`{}` as types.
- [ ] Unions have a discriminant and exhaustive handling.
- [ ] IDs and money that must not mix are branded.
- [ ] Types derived from schemas/consts, not duplicated by hand.
- [ ] Generic parameters each appear at least twice.

Sources:
- https://www.typescriptlang.org/docs/handbook/2/narrowing.html
- https://www.typescriptlang.org/docs/handbook/2/generics.html
- https://www.typescriptlang.org/docs/handbook/2/mapped-types.html
- https://www.typescriptlang.org/docs/handbook/2/conditional-types.html
- https://www.typescriptlang.org/docs/handbook/utility-types.html
- https://www.typescriptlang.org/docs/handbook/release-notes/typescript-5-0.html
- https://www.typescriptlang.org/docs/handbook/release-notes/typescript-5-4.html
