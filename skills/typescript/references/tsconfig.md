# tsconfig: strict configuration and TS 6/7 migration

## Version facts (verified late 2026)

- TypeScript 6.0 (March 2026) is the last JavaScript-based compiler. It changed defaults:
  `strict: true`, `module: esnext`, `target` floats to the latest ES (`es2025`), `types: []`,
  `rootDir` = directory containing tsconfig, `noUncheckedSideEffectImports: true`,
  `libReplacement: false`. `esModuleInterop`/`allowSyntheticDefaultImports` can no longer be `false`.
- TypeScript 7.0 (July 2026) is the native Go port, roughly 8-12x faster on full builds. Same
  defaults as 6.0. Everything deprecated in 6.0 is a hard error. It ships **no compiler API**
  yet (planned for 7.1), so typescript-eslint, Vue/Astro/Svelte/MDX checkers and language
  service plugins still need 6.x.
- `strict` does NOT include `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`,
  `noImplicitOverride`, `noPropertyAccessFromIndexSignature` - you must add them.

### Removed/deprecated options (do not write these)

| Option | Replacement |
|--------|-------------|
| `baseUrl` | `paths` with explicit relative targets, or `package.json` `imports` (`#/*`) |
| `moduleResolution: "node"` / `"node10"` / `"classic"` | `nodenext` (Node) or `bundler` (Vite/Next/Astro) |
| `target: "es5"`, `downlevelIteration` | `target: "es2022"` or later; let the bundler down-level |
| `module: "amd" \| "umd" \| "system" \| "none"`, `outFile` | ESM + a bundler |
| `alwaysStrict: false` | nothing - all code is strict |
| `import x from "y" assert {...}` | `import x from "y" with { type: "json" }` |
| `module Foo {}` namespace syntax | `namespace Foo {}` - but prefer plain ES modules |

`"ignoreDeprecations": "6.0"` silences them on 6.0 only; it is a migration crutch, not a fix.

### Running 7.0 while tools need 6.0's API

```json
{
  "devDependencies": {
    "@typescript/native": "npm:typescript@^7.0.2",
    "typescript": "npm:@typescript/typescript6@^6.0.2"
  }
}
```

This is the pattern the TS team documents: the aliased 7.0 package provides `tsc` (fast type
checking), and `@typescript/typescript6` provides `tsc6` and re-exports the 6.0 API, so
`import ts from "typescript"` inside typescript-eslint keeps working. Verify with
`npx tsc --version` after installing. Simplest safe default for a
project that uses typescript-eslint typed linting: stay on `typescript@^6` until 7.1 ships the
API, and try 7.0 in CI with `npx -p typescript@7 tsc --noEmit` for speed checks.

## Recommended flags and why

| Flag | Value | Why |
|------|-------|-----|
| `strict` | `true` | Default in 6+, write it anyway so intent survives tool changes. |
| `noUncheckedIndexedAccess` | `true` | `arr[i]` and `record[key]` become `T \| undefined`. Catches the most common runtime `undefined` bug. |
| `exactOptionalPropertyTypes` | `true` (apps), consider `false` (code heavy on 3rd-party types) | `{ a?: string }` no longer accepts `{ a: undefined }`. See trade-off below. |
| `noImplicitOverride` | `true` | Subclass methods must say `override`; renames in the base class become errors. |
| `noImplicitReturns` | `true` | Every code path returns. |
| `noFallthroughCasesInSwitch` | `true` | Prevents accidental fallthrough. |
| `noPropertyAccessFromIndexSignature` | `true` | Forces `obj["key"]` for index signatures, so dotted access always means a declared property. |
| `verbatimModuleSyntax` | `true` | Imports are emitted exactly as written; type-only imports must use `import type`. Required for correct ESM, and for Node type stripping. |
| `isolatedModules` | `true` | Each file transpilable alone (esbuild, swc, Bun, Node stripping). |
| `erasableSyntaxOnly` | `true` when running `.ts` directly in Node | Errors on `enum`, value `namespace`, parameter properties - syntax Node cannot strip. |
| `skipLibCheck` | `true` | Do not type-check `node_modules` `.d.ts`; huge speedup, little loss. |
| `forceConsistentCasingInFileNames` | `true` | Avoid macOS/Linux import casing bugs. |
| `resolveJsonModule` | `true` if you import JSON | - |
| `declaration` + `declarationMap` | `true` for libraries | Consumers get types and go-to-source. |
| `isolatedDeclarations` | `true` for libraries | Forces explicit types on exports so `.d.ts` can be generated per file (fast, parallel). |
| `noUnusedLocals` / `noUnusedParameters` | leave to the linter | Compiler errors on unused vars block quick experiments; lint warns instead. |

### `noUncheckedIndexedAccess` in practice

```ts
const users: User[] = await load();

// Bad: compiles without the flag, crashes on empty array
const first = users[0];
console.log(first.name);

// Good: the flag forces handling
const first = users[0];
if (!first) throw new Error("no users");
console.log(first.name);

// Iteration does not need checks - prefer it over index loops
for (const u of users) console.log(u.name);
const names = users.map((u) => u.name);
```

When you know the index is valid (just checked `length`), use `users.at(-1)!` only right after
the check; otherwise narrow.

### `exactOptionalPropertyTypes` trade-off

```ts
interface Options { timeout?: number }

// With the flag:
const a: Options = {};                    // ok
const b: Options = { timeout: undefined }; // error: undefined is not number

// Spreading conditionally is the idiomatic fix
function make(timeout: number | undefined): Options {
  return { ...(timeout !== undefined && { timeout }) };
}

// Or declare that undefined is meaningful
interface Patch { timeout?: number | undefined }
```

Pros: "missing" vs "present but undefined" become different, matching `in` checks,
`Object.keys`, JSON serialization and PATCH semantics. Cons: friction with libraries whose
types were written without it (some React/ORM types), and with Zod `.optional()` outputs
(Zod 4 models `.optional()` as `T | undefined` on the property). Default: on for new
application code; if it produces more than a handful of library-type errors, turn it off rather
than sprinkling casts.

## module / moduleResolution matrix

| Project | `module` | `moduleResolution` | Notes |
|---------|----------|--------------------|-------|
| Node server/CLI, published library | `nodenext` | `nodenext` | Relative imports need extensions (`./x.js`, or `./x.ts` with `rewriteRelativeImportExtensions`). Honors `exports`/`imports`. |
| Vite, Next.js, Astro, any bundled app | `esnext` (or `preserve`) | `bundler` | Extensionless imports allowed; bundler resolves. |
| Bun | `preserve` | `bundler` | Matches `bun init`; Bun resolves everything. |
| Code run with `node file.ts` | `nodenext` | `nodenext` | Plus `erasableSyntaxOnly`, `allowImportingTsExtensions` + `noEmit` (or `rewriteRelativeImportExtensions` if emitting). |

## lib and target

- `target`: `es2022` is a safe floor for Node 20+ and evergreen browsers; `es2024`/`es2025` for
  Node 22+/24. Bundled apps: the bundler decides output; `target` only affects type checking of
  syntax.
- `lib`: match the runtime. Node: `["es2024"]` (no `dom`). Browser: `["es2024", "dom"]` - since
  6.0, `dom.iterable` and `dom.asynciterable` are merged into `dom`. `esnext` adds Temporal and
  `Map.prototype.getOrInsert` types.

## Paths without baseUrl

```jsonc
// package.json - preferred, works at runtime too (Node, Bun, bundlers)
{ "imports": { "#/*": "./src/*" } }
```

```ts
import { db } from "#/db/client.js"; // nodenext: keep the extension
```

```jsonc
// tsconfig.json - only if a bundler needs aliases; Node ignores this
{ "compilerOptions": { "paths": { "@/*": ["./src/*"] } } }
```

`paths` does not change emitted code; Node will not resolve `@/x` at runtime. Prefer `imports`.

## Project references and monorepos

- One `tsconfig.base.json` at the root with compiler options only; each package `extends` it and
  sets `include`, `rootDir`, `outDir`.
- Use `composite: true` + `references` for packages that build `.d.ts` other packages consume;
  build with `tsc -b`. For apps that only type-check, `noEmit` and no references is fine.
- Keep tests type-checked: include `test/**` or `**/*.test.ts` in a tsconfig (a separate
  `tsconfig.test.json` if test globals differ).

## Review checklist

- [ ] `strict`, `noUncheckedIndexedAccess`, `noImplicitOverride`, `verbatimModuleSyntax` on.
- [ ] `types` lists exactly the global type packages needed.
- [ ] No `baseUrl`, `node10`, `es5`, `outFile`, `downlevelIteration`, `ignoreDeprecations`.
- [ ] `module`/`moduleResolution` pair matches the runtime (table above).
- [ ] `lib` excludes `dom` for server code.
- [ ] `skipLibCheck: true`; tests are included in some tsconfig.
- [ ] `tsc --noEmit` runs in CI.

Sources:
- https://devblogs.microsoft.com/typescript/announcing-typescript-6-0/
- https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/
- https://www.typescriptlang.org/tsconfig/
- https://www.typescriptlang.org/docs/handbook/modules/reference.html
- https://nodejs.org/api/typescript.html
