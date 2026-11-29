# Tooling (pnpm, ESLint, Biome) and project structure

## pnpm

pnpm 11 (2026) requires Node 22+. Notable defaults: dependencies may **not** run install scripts
unless listed in `allowBuilds`; `minimumReleaseAge` = 1440 minutes (packages published in the
last 24h are not resolved - supply-chain protection); `strictDepBuilds: true`. Non-auth settings
live in `pnpm-workspace.yaml`, not `.npmrc` or the `package.json` `pnpm` field.

```yaml
# pnpm-workspace.yaml
packages:
  - "apps/*"
  - "packages/*"

allowBuilds:
  esbuild: true
  "@prisma/engines": true
  sharp: true

catalog:            # one version for shared deps across the workspace
  typescript: ^6.0.2
  zod: ^4.1.0
  vitest: ^4.0.0
```

```json
// package.json (root)
{
  "private": true,
  "type": "module",
  "packageManager": "pnpm@11.28.8",
  "engines": { "node": ">=24" },
  "scripts": {
    "typecheck": "tsc --noEmit",
    "lint": "eslint .",
    "format": "prettier --write .",
    "test": "vitest run",
    "check": "pnpm typecheck && pnpm lint && pnpm test"
  }
}
```

Rules:
- Commit `pnpm-lock.yaml`; CI uses `pnpm install --frozen-lockfile` (or `pnpm ci`).
- Workspace deps: `"@acme/contracts": "workspace:*"`; shared versions: `"zod": "catalog:"`.
- Run commands in one package with `pnpm -F <name> <script>`; across all with `pnpm -r <script>`.
- Do not hoist-hack (`shamefully-hoist`) to fix phantom dependencies - add the missing dependency
  to the package that imports it.
- Use `pnpm dlx` (or `pnx`) instead of global installs for one-off CLIs.
- When pnpm prints "ignored build scripts", review the package before adding it to `allowBuilds`.

## Lint + format: choose one setup

| Setup | Pick when |
|-------|-----------|
| **Biome 2** (lint + format, one binary) | New projects; speed matters; you do not need ESLint-only plugins. Type-aware rules (e.g. `noFloatingPromises`) work without `tsc`. |
| **ESLint 10 + typescript-eslint + Prettier** | You need typed rules beyond Biome's set, framework plugins (Next, Astro, Storybook, Tailwind class sorting), or the team already standardizes on it. |

Do not run both linters on the same files. Biome can replace Prettier even in an ESLint setup
(`biome format`), but keep exactly one formatter.

### ESLint 10 (flat config only)

ESLint 10 (Feb 2026) removed eslintrc entirely; ESLint 9 reached end of life in Aug 2026.
`defineConfig` from `eslint/config` replaces `tseslint.config()` (deprecated). Typed linting
needs the TS 6.x compiler API (TS 7.0 has no API yet).

See `${CLAUDE_SKILL_DIR}/examples/eslint.config.js` for the full file. Key parts:

```js
import js from "@eslint/js";
import { defineConfig, globalIgnores } from "eslint/config";
import tseslint from "typescript-eslint";

export default defineConfig(
  globalIgnores(["dist/", "coverage/", "**/*.gen.ts"]),
  js.configs.recommended,
  tseslint.configs.strictTypeChecked,
  tseslint.configs.stylisticTypeChecked,
  {
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
  },
);
```

High-value typed rules (all in `strictTypeChecked`): `no-floating-promises`,
`no-misused-promises`, `await-thenable`, `no-unsafe-assignment`/`-member-access`/`-call`/
`-return`/`-argument`, `only-throw-error`, `switch-exhaustiveness-check` (enable explicitly),
`no-unnecessary-condition`, `restrict-template-expressions`, `prefer-nullish-coalescing`.

Typed linting is slower; `projectService: true` is the recommended (fast, zero-config) way to
supply type info. Disable type-checked rules for JS config files with
`tseslint.configs.disableTypeChecked` scoped to `**/*.js`.

### Biome 2

```json
{
  "$schema": "https://biomejs.dev/schemas/2.4.0/schema.json",
  "vcs": { "enabled": true, "clientKind": "git", "useIgnoreFile": true },
  "files": { "includes": ["**", "!**/dist", "!**/*.gen.ts"] },
  "formatter": { "enabled": true, "indentStyle": "space", "lineWidth": 100 },
  "linter": {
    "enabled": true,
    "rules": {
      "recommended": true,
      "suspicious": { "noExplicitAny": "error" },
      "nursery": { "noFloatingPromises": "error" }
    },
    "domains": { "react": "recommended", "test": "recommended" }
  },
  "assist": { "actions": { "source": { "organizeImports": "on" } } }
}
```

- Scripts: `"lint": "biome check ."`, `"lint:fix": "biome check --write ."`; CI: `biome ci .`.
- Domains (`react`, `next`, `solid`, `test`, ...) group framework rules; Biome auto-enables them
  from `package.json` dependencies, set them explicitly to be deterministic.
- Some rules live in `nursery` and may graduate/rename between minors - check
  `biome migrate --write` after upgrading. Match the `$schema` version to the installed version.
- Migrating: `biome migrate eslint --write` and `biome migrate prettier --write` port configs.

## Scripts every project has

| Script | Command | Gate |
|--------|---------|------|
| `typecheck` | `tsc --noEmit` (`tsc -b` with references) | CI + before done |
| `lint` | `eslint .` / `biome check .` | CI |
| `test` | `vitest run` | CI |
| `build` | framework build or `tsc -p tsconfig.build.json` | CI on main |

Pre-commit hooks (lefthook, husky + lint-staged) are optional; CI is the gate that matters.

## Project structure

### Application (service or app)

```
src/
  main.ts              # composition root: read env, wire deps, start server
  env.ts               # Zod-validated env
  users/               # feature folder (bounded context)
    routes.ts          # HTTP adapter: parse input, call service, map output
    service.ts         # use cases; pure-ish, depends on interfaces
    repo.ts            # DB access
    schemas.ts         # Zod schemas + inferred types for this feature
    users.test.ts
  shared/
    errors.ts          # AppError hierarchy, Result helpers
    logger.ts
test/                  # integration/e2e tests, fixtures
```

Rules:
- Group by feature, not by layer (`controllers/`, `services/` folders across all features scale
  badly). Cross-feature imports go through the feature's public module.
- `main.ts` is the only place that instantiates infrastructure; everything else receives
  dependencies as parameters (makes tests trivial without mocking frameworks).
- Avoid barrel files (`index.ts` re-exporting everything) inside apps: they create import cycles
  and slow bundlers/tests. Use them only as the deliberate public entry of a package.
- Co-locate unit tests with code (`*.test.ts`); keep e2e under `test/` or `e2e/`.
- Generated code (`*.gen.ts`, Prisma client, OpenAPI clients) is excluded from lint and never
  edited by hand.

### Monorepo (pnpm workspaces)

```
apps/
  web/                 # Next/Astro/Vite app
  api/                 # Node service
packages/
  contracts/           # Zod schemas + types shared by web and api
  ui/                  # shared React components
  tsconfig/            # shared tsconfig bases (or tsconfig.base.json at root)
pnpm-workspace.yaml
tsconfig.base.json
```

- Add Turborepo or Nx only when task caching across many packages pays off; `pnpm -r` is enough
  for a handful of packages.
- Internal packages can export `.ts` sources directly (`"exports": { ".": "./src/index.ts" }`)
  when every consumer is bundled or uses `tsx`/Bun; publishable packages build to `dist/`.

## Dependency hygiene

- Before adding a dependency, check if the platform covers it (`fetch`, `URL`, `crypto`,
  `structuredClone`, `Intl`, `node:util.parseArgs`, `node:test`), or an existing dependency does.
- `pnpm why <pkg>` to see why something is installed; `pnpm outdated -r` to review updates.
- Use `pnpm audit` in CI; Renovate/Dependabot for updates with grouped minor bumps.

Sources:
- https://pnpm.io/blog/releases/11.0
- https://pnpm.io/workspaces
- https://pnpm.io/catalogs
- https://eslint.org/blog/2026/02/eslint-v10.0.0-released/
- https://eslint.org/docs/latest/use/configure/configuration-files
- https://typescript-eslint.io/getting-started/typed-linting/
- https://typescript-eslint.io/users/configs/
- https://biomejs.dev/blog/biome-v2/
- https://biomejs.dev/reference/configuration/
