---
description: TypeScript 6/7 practice - strict tsconfig, type design (unions, branded types, satisfies, generics), Zod validation at boundaries, Result-style errors, ESM, Node vs Bun, pnpm, ESLint/Biome, project layout. Use when writing, reviewing or configuring any TypeScript code, tsconfig, package.json or lint setup.
---

# TypeScript

Baseline (late 2026): TypeScript 7.0 (native Go compiler, `tsc` from `typescript@7`) is stable;
6.0 is the last JS-based release and still needed by tools that use the compiler API
(typescript-eslint, Vue/Astro/Svelte checkers). Both default `strict: true`, `module: esnext`,
`types: []`, `noUncheckedSideEffectImports: true`.

## Core rules

- Keep `strict` on and add `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`,
  `noImplicitOverride`, `verbatimModuleSyntax`, `isolatedModules`. Never set `strict: false` to
  silence errors - fix the types.
- Set `types` explicitly (`["node"]`, `["bun"]`, `["vite/client"]`) - since 6.0 nothing from
  `@types` is auto-loaded, so missing globals are a config bug, not a code bug.
- Never use `baseUrl`, `moduleResolution: node`/`node10`, `target: es5`, `outFile`,
  `downlevelIteration` - deprecated in 6.0, hard errors in 7.0. Use `#/` subpath imports or
  `paths` instead of `baseUrl`.
- Never use `any`. Use `unknown` and narrow. If an escape hatch is unavoidable, isolate it in one
  function with a comment and a test.
- Validate every value crossing a trust boundary (HTTP body, env vars, JSON files, localStorage,
  third-party API responses) with Zod and derive the type with `z.infer`. Never `as` an external
  value into a type - a cast is a lie the compiler cannot check.
- Model state as discriminated unions, not bags of optional fields. Finish every `switch` over a
  union with an exhaustive `never` check.
- Use `satisfies` to check a literal against a type without widening it; use `as const` for
  literal tuples and lookup tables. Reach for `as` only for proven-safe narrowing the compiler
  cannot see.
- Prefer `type` aliases for unions/compositions, `interface` for object shapes meant to be extended.
  Pick one per codebase for plain objects and stay consistent.
- Do not use `enum` or `namespace` - they emit runtime code and break Node type stripping
  (`erasableSyntaxOnly`). Use `as const` objects plus a derived union.
- Throw only `Error` subclasses, never strings or plain objects. Use a `Result` type for expected
  failures the caller must handle; throw for bugs and truly exceptional conditions.
- Every Promise is awaited, returned, or explicitly `void`-ed. Enable `no-floating-promises`.
- Ship ESM only (`"type": "module"`). Use `import type` for type-only imports (enforced by
  `verbatimModuleSyntax`).
- Use pnpm with a committed lockfile and `packageManager` field; pin Node via `engines` and
  `.nvmrc`/`mise`.
- Export explicit return types from public module APIs; let inference handle locals.

## Decision tables

| Need | Use | Not |
|------|-----|-----|
| Fixed set of string values | `const X = {...} as const` + `type X = (typeof X)[keyof typeof X]` | `enum` |
| Check config/literal shape, keep literal types | `satisfies T` | `: T` annotation (widens) or `as T` |
| Distinguish IDs of the same primitive | branded type `string & { readonly __brand: "UserId" }` | plain `string` |
| Expected failure (not found, invalid input) | `Result<T, E>` return | `throw` |
| Programmer error / invariant broken | `throw new Error(...)` | Result |
| Parse untrusted data | `schema.safeParse()` | `JSON.parse(x) as T` |

| Tool choice | Default | Deviate when |
|-------------|---------|--------------|
| Runtime | Node 26 (Active LTS since Oct 2026; 24 is maintenance LTS) | Bun when you want built-in test/bundler/sqlite and fast startup, and all deps are Bun-compatible |
| Run TS directly | Node type stripping (`node file.ts`) or `tsx` | Need `paths`/decorators/enums: compile with `tsc` or a bundler |
| Package manager | pnpm (workspaces for monorepos) | Bun projects: `bun install` |
| Lint + format | Biome 2 (one tool, fast, type-aware rules without tsc) | Need typescript-eslint typed rules or framework plugins: ESLint 10 flat config + Prettier |
| Library build | `tsc` (or `tsdown`) emitting ESM + `.d.ts` | - |
| App build | the framework/Vite bundler; `tsc --noEmit` for type checking | - |
| Validation | Zod 4 (`zod/mini` for bundle-critical frontends) | Valibot for the smallest bundle |

## Workflow

1. Start from `${CLAUDE_SKILL_DIR}/examples/tsconfig.json`; adjust `module`/`moduleResolution`
   (`nodenext` for Node libraries/servers, `bundler` for Vite/Next/Astro apps).
2. Add `typecheck` (`tsc --noEmit`), `lint`, `test` scripts; run all three before declaring done.
3. Define schemas at the edges first, derive types from them, keep the core free of I/O.

## References

- `${CLAUDE_SKILL_DIR}/references/tsconfig.md` - read when creating or reviewing a tsconfig, migrating to TS 6/7, or a flag's trade-off is unclear.
- `${CLAUDE_SKILL_DIR}/references/type-design.md` - read when designing domain types: unions, branded types, satisfies, generics, utility/mapped/conditional types, enum/any pitfalls.
- `${CLAUDE_SKILL_DIR}/references/validation-zod.md` - read when parsing request bodies, env vars, API responses or forms with Zod 4.
- `${CLAUDE_SKILL_DIR}/references/errors.md` - read when deciding throw vs Result, writing custom errors, or handling async failures.
- `${CLAUDE_SKILL_DIR}/references/modules-runtime.md` - read for ESM/CJS issues, package.json `exports`, Node vs Bun, running TS without a build.
- `${CLAUDE_SKILL_DIR}/references/tooling-structure.md` - read when setting up pnpm, ESLint flat config or Biome, scripts, or a project/monorepo layout.
- `${CLAUDE_SKILL_DIR}/examples/tsconfig.json` - strict base tsconfig to copy.
- `${CLAUDE_SKILL_DIR}/examples/eslint.config.js` - ESLint 10 + typescript-eslint typed config to copy.

## Related skills

- `react` - React/Next/Astro specifics on top of this.
- `api-design` - HTTP contract design; this skill covers the TS side of validating it.
- `testing` - Vitest setup and test strategy.
