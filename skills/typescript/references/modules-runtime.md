# Modules (ESM) and runtimes (Node vs Bun)

## ESM by default

- Set `"type": "module"` in every package.json. `.ts`/`.js` files are ESM; use `.cts`/`.cjs`
  only for a config file a tool still loads as CommonJS.
- Do not publish dual ESM+CJS packages unless a real consumer needs CJS. Since Node 22.12/20.19,
  `require(esm)` works for synchronous ESM graphs (no top-level `await`), so ESM-only libraries
  are consumable from CJS.
- `verbatimModuleSyntax: true`: write `import type { User } from "./user.js"` for types. Mixed
  imports: `import { type User, createUser } from "./user.js"`.
- No `require`, `module.exports`, `__dirname`, `__filename` in ESM. Use
  `import.meta.dirname` / `import.meta.filename` (Node 20.11+, Bun) and
  `new URL("./file.txt", import.meta.url)`.
- Top-level `await` is fine in applications; avoid it in libraries (blocks `require(esm)` and
  importer startup).

### Import specifiers under `nodenext`

```ts
// Bad (nodenext): extensionless relative import fails at runtime in Node
import { db } from "./db";

// Good: write the runtime extension (.js), TS maps it to db.ts
import { db } from "./db.js";

// Or, when running .ts directly / emitting with rewriting:
// tsconfig: "allowImportingTsExtensions": true (with noEmit) or "rewriteRelativeImportExtensions": true
import { db } from "./db.ts";
```

Under `moduleResolution: bundler` (Vite/Next/Astro), extensionless imports are fine.

### JSON imports

```ts
import pkg from "../package.json" with { type: "json" }; // `assert` is deprecated
```

## package.json for a library

```json
{
  "name": "@acme/contracts",
  "version": "1.2.0",
  "type": "module",
  "exports": {
    ".": {
      "types": "./dist/index.d.ts",
      "default": "./dist/index.js"
    },
    "./schemas": {
      "types": "./dist/schemas.d.ts",
      "default": "./dist/schemas.js"
    },
    "./package.json": "./package.json"
  },
  "files": ["dist"],
  "sideEffects": false,
  "engines": { "node": ">=22.12" }
}
```

- `exports` is the public API: anything not listed cannot be imported. `types` must come first
  inside each condition object.
- `sideEffects: false` lets bundlers tree-shake.
- Validate with `publint` and `@arethetypeswrong/cli` (`attw --pack`) before publishing.
- Internal monorepo packages consumed only by bundlers/TS can point `exports` at `./src/index.ts`
  (no build step) - the "internal package" pattern. Do not publish those to npm.

### Subpath imports (`#/`)

```json
{ "imports": { "#/*": "./src/*" } }
```

Works in Node, Bun, Vite and TS (`nodenext`/`bundler`, TS 6.0 supports the `#/` prefix). It is
the replacement for `baseUrl` aliases and needs no bundler plugin.

## Running TypeScript

| Option | Type-checks | Supports enums/decorators/`paths` | Use for |
|--------|-------------|-----------------------------------|---------|
| `node file.ts` (type stripping) | No | No (erasable syntax only) | scripts, servers written in erasable TS |
| `tsx file.ts` | No | Yes (esbuild) | dev loop when code uses non-erasable syntax |
| `bun file.ts` | No | Yes | Bun projects |
| `tsc` then `node dist/x.js` | Yes | Yes | production builds of Node services/libraries |
| Vite/Next/Astro dev server | No (separate `tsc --noEmit`) | Yes | frontend apps |

None of the runners type-check. Always run `tsc --noEmit` in CI and before declaring work done.

### Node native type stripping

- On by default since Node 22.18 / 23.6; marked stable in Node 24.12 and 25.2. Node 26 is the
  active LTS line in late 2026.
- Node replaces type annotations with whitespace; it ignores tsconfig (no `paths`, no
  down-leveling). Unsupported: `enum`, namespaces with values, parameter properties, decorators,
  `import x = require()`. Enable `erasableSyntaxOnly` so `tsc` flags these.
- Type-only imports must use `import type` (otherwise Node tries to import a type at runtime):
  `verbatimModuleSyntax: true` enforces it.
- Files in `node_modules` are not stripped; packages must ship JS.

```jsonc
// tsconfig for code run via `node src/main.ts`
{
  "compilerOptions": {
    "module": "nodenext",
    "moduleResolution": "nodenext",
    "target": "es2024",
    "noEmit": true,
    "allowImportingTsExtensions": true,
    "erasableSyntaxOnly": true,
    "verbatimModuleSyntax": true,
    "types": ["node"]
  }
}
```

## Node vs Bun

| Aspect | Node 26 LTS | Bun 1.x |
|--------|-------------|---------|
| Compatibility | reference implementation | high but not total (native addons, some `node:` APIs, edge cases in streams/worker_threads) |
| TS execution | type stripping (erasable only) | full transpile, `paths` honored |
| Test runner | `node --test` (basic) - use Vitest | `bun test` (Jest-like, fast) |
| Package manager | pnpm | `bun install` (text `bun.lock`) |
| Built-ins | `fetch`, `WebSocket`, `node:sqlite` (stabilizing), watch mode, `--env-file` | `Bun.serve`, `bun:sqlite`, `Bun.file`, S3, Postgres client, bundler, `.env` auto-load |
| Hosting | everywhere | most container hosts; fewer managed platforms |
| Types package | `@types/node` | `@types/bun` |

Default to Node for production services and libraries; choose Bun deliberately for tooling,
scripts and greenfield apps where its built-ins remove dependencies. When targeting both, use
only `node:` APIs and web standards (`fetch`, `Request`, `Response`, `URL`, `crypto.subtle`)
and test on both in CI. Hono and similar web-standard frameworks run unchanged on Node, Bun,
Deno and edge runtimes.

## Web-standard APIs first

Prefer platform APIs over packages: `fetch` (not axios/node-fetch), `URL`/`URLSearchParams`,
`crypto.randomUUID()`, `structuredClone`, `AbortController`, `TextEncoder`, `ReadableStream`,
`Intl.*`, `Array.prototype.toSorted/toReversed/with`, `Object.groupBy`, `Promise.withResolvers`,
`Set` methods (`union`, `intersection`, ES2025). Temporal is in `lib: esnext` types and ships in Node 26
in modern engines; use it for date math where available, otherwise `date-fns`.

## Env files

- Node: `node --env-file=.env --env-file-if-exists=.env.local src/main.ts`. Bun loads `.env`
  automatically. No `dotenv` dependency needed for either.
- Validate the result with a Zod schema (see `validation-zod.md`); commit `.env.example`, never
  `.env`.

## Common module errors

| Error | Cause | Fix |
|-------|-------|-----|
| `ERR_MODULE_NOT_FOUND` for `./x` | missing extension under Node ESM | import `./x.js` (or `.ts` with the flags above) |
| `ERR_REQUIRE_ESM` / `require() of ES Module` | old Node or ESM with top-level await | upgrade Node (>=22.12), or `await import()` |
| `ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX` | enum/namespace/param property under Node stripping | rewrite to erasable syntax, or use `tsx` |
| `does not provide an export named X` | importing a type without `import type`, or CJS named export detection failed | `import type`, or default-import the CJS module and destructure |
| TS2307 cannot find module with `@/x` at runtime | `paths` is compile-time only | use `imports` `#/*` or a bundler alias |
| Globals like `process` missing | TS 6+ `types: []` default | `"types": ["node"]` |

Sources:
- https://nodejs.org/api/typescript.html
- https://nodejs.org/api/esm.html
- https://nodejs.org/api/packages.html
- https://nodejs.org/api/modules.html#loading-ecmascript-modules-using-require
- https://www.typescriptlang.org/docs/handbook/modules/reference.html
- https://bun.sh/docs/runtime/nodejs-apis
- https://nodejs.org/en/about/previous-releases
- https://devblogs.microsoft.com/typescript/announcing-typescript-6-0/
