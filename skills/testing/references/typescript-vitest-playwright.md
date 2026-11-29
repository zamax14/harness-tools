# TypeScript: Vitest, Testing Library, Playwright

Versions (late 2026): Vitest 5.x (5.0 released 2026-09; needs Node >= 22 and Vite >= 6.4),
Playwright 1.5x, Testing Library React 16 + user-event 14, MSW 2. Full config template:
`${CLAUDE_SKILL_DIR}/examples/vitest.config.ts`.

## 1. Which tool for which test

| Test | Tool | Environment |
|---|---|---|
| Pure TS (utils, reducers, zod schemas, date math) | Vitest | `node` (default) |
| React component behaviour | Vitest + Testing Library | `jsdom` (or happy-dom), or Vitest Browser Mode for real-browser fidelity |
| Hooks (TanStack Query, custom hooks) | `renderHook` from `@testing-library/react` | `jsdom` |
| Network-dependent components | Above + MSW | same |
| Critical user journeys, routing, auth, real backend | Playwright Test | real browsers |
| Next.js async Server Components | Playwright (Vitest cannot render async RSC) | real server |

## 2. Vitest essentials

```ts
// vitest.config.ts
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    restoreMocks: true,          // restore vi.spyOn originals after each test
    unstubEnvs: true,            // undo vi.stubEnv
    unstubGlobals: true,         // undo vi.stubGlobal
  },
});
```

```ts
// vitest.setup.ts
import "@testing-library/jest-dom/vitest";   // toBeInTheDocument, toHaveAccessibleName, ...
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => cleanup());                  // only needed when globals: false
```

- Monorepo or mixed environments: use `test.projects` in the root config (the separate workspace
  file was removed in Vitest 4). In Vitest 5 inline projects extend the root config by default,
  and config files are **not** searched in parent directories: run Vitest from the directory
  that holds the config or pass `--config`.
- Prefer explicit imports (`import { describe, it, expect, vi } from "vitest"`) over
  `globals: true`; types work without extra tsconfig entries.
- TypeScript strict applies to tests too; `vitest --typecheck` runs `*.test-d.ts` type tests
  (`expectTypeOf`).

### Vitest 5 changes that break old suites

- Mock call history is **cleared before each test by default**. Tests that relied on calls
  accumulated across tests break (good: they were order-dependent).
- **Unawaited async assertions fail the test**: always `await expect(promise).resolves...` and
  `await expect.element(...)`.
- `expect.poll` fails when it times out; `toThrow("")` matches any error (use a regex to check an
  empty message).
- `sequential` option removed; use `concurrent: false`.
- Reporter output and attachments default to `.vitest/`; update CI artifact paths.
- Browser mode: `locators.exact` on by default; built-in `toHaveTextContent` is strict, use
  `toMatchTextContent` for substring matching.

### Mocking modules and time

```ts
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("./analytics", () => ({ track: vi.fn() }));    // hoisted; top level only

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-01-31T12:00:00Z"));
});
afterEach(() => vi.useRealTimers());

it("expires the session after 30 minutes", () => {
  const s = startSession();
  vi.advanceTimersByTime(30 * 60_000);
  expect(s.isExpired()).toBe(true);
});
```

`vi.mock` is hoisted above imports; reference outer variables only through `vi.hoisted(...)`.
Mock your own modules only when they are boundaries (analytics, API client); otherwise render
the real thing with MSW at the network.

## 3. Testing Library: test like a user

Query priority (most to least preferred):

1. `getByRole(role, { name })` - mirrors the accessibility tree; doubles as an a11y check.
2. `getByLabelText` - form fields.
3. `getByPlaceholderText`, `getByText`, `getByDisplayValue`.
4. `getByAltText`, `getByTitle`.
5. `getByTestId` - last resort for non-semantic elements.

```tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { LoginForm } from "./LoginForm";

it("submits trimmed credentials", async () => {
  const user = userEvent.setup();                 // create before render
  const onSubmit = vi.fn();
  render(<LoginForm onSubmit={onSubmit} />);

  await user.type(screen.getByLabelText(/email/i), "  ann@example.com ");
  await user.type(screen.getByLabelText(/password/i), "s3cret!");
  await user.click(screen.getByRole("button", { name: /sign in/i }));

  expect(onSubmit).toHaveBeenCalledWith({ email: "ann@example.com", password: "s3cret!" });
});

it("shows a validation error for an invalid email", async () => {
  const user = userEvent.setup();
  render(<LoginForm onSubmit={vi.fn()} />);

  await user.type(screen.getByLabelText(/email/i), "nope");
  await user.click(screen.getByRole("button", { name: /sign in/i }));

  expect(await screen.findByRole("alert")).toHaveTextContent(/valid email/i);
});
```

Rules and anti-patterns:

| Do | Do not | Why |
|---|---|---|
| `userEvent.setup()` + `await user.click()` | `fireEvent.click()` | user-event fires the full event sequence (pointer, focus, input) |
| `await screen.findByText()` for async UI | `waitFor(() => getByText())` wrappers, or `setTimeout` | `findBy*` = `getBy*` + retry |
| `expect(screen.queryByRole("dialog")).not.toBeInTheDocument()` | `getBy*` for absence | `getBy*` throws |
| `screen.*` queries | Destructuring queries from `render()` | Consistent, no stale container |
| Assert visible output / callbacks | Assert component state, hook internals, class names | Implementation details |
| One `waitFor` with one assertion inside | Side effects inside `waitFor` | Callback runs many times |

### Providers: TanStack Query, router

```tsx
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";

export function renderWithClient(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },  // fail fast, no GC timers
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}
```

New `QueryClient` per test (shared cache leaks data between tests). Disable retries or error-state
tests wait through backoff. Serve data with MSW, not by mocking `useQuery`.

### Vitest Browser Mode (real browser)

Use when jsdom gaps matter (layout, `IntersectionObserver`, CSS, canvas, focus management).

```ts
// vitest.config.ts (browser project)
import { playwright } from "@vitest/browser-playwright";
export default defineConfig({
  test: {
    browser: { enabled: true, provider: playwright(), instances: [{ browser: "chromium" }] },
  },
});
```

```tsx
import { render } from "vitest-browser-react";
it("loads the greeting", async () => {
  const screen = render(<Fetch url="/greeting" />);
  await screen.getByText("Load Greeting").click();
  await expect.element(screen.getByRole("heading")).toHaveTextContent("hello there");
});
```

## 4. Playwright Test (E2E)

```ts
// playwright.config.ts
import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? [["html", { open: "never" }], ["github"]] : "list",
  use: { baseURL: "http://localhost:3000", trace: "on-first-retry" },
  projects: [
    { name: "setup", testMatch: /.*\.setup\.ts/ },
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], storageState: "playwright/.auth/user.json" },
      dependencies: ["setup"],
    },
  ],
  webServer: { command: "pnpm build && pnpm start", url: "http://localhost:3000",
               reuseExistingServer: !process.env.CI },
});
```

```ts
// e2e/auth.setup.ts - log in once, reuse the storage state
import { expect, test as setup } from "@playwright/test";

setup("authenticate", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(process.env.E2E_USER!);
  await page.getByLabel("Password").fill(process.env.E2E_PASSWORD!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("navigation")).toContainText("Dashboard");
  await page.context().storageState({ path: "playwright/.auth/user.json" });
});
```

```ts
// e2e/checkout.spec.ts
import { expect, test } from "@playwright/test";

test("user can buy a book", async ({ page }) => {
  await page.goto("/books/dune");
  await page.getByRole("button", { name: "Add to cart" }).click();
  await page.getByRole("link", { name: "Cart (1)" }).click();
  await page.getByRole("button", { name: "Checkout" }).click();
  await expect(page.getByRole("heading", { name: "Order confirmed" })).toBeVisible();
});
```

Rules:

- **Web-first assertions** (`await expect(locator).toBeVisible()`, `toHaveText`, `toHaveURL`)
  auto-retry. Never `page.waitForTimeout()`; never `expect(await locator.isVisible()).toBe(true)`
  (no retry).
- Role/label locators, same priority as Testing Library. `data-testid` only as fallback.
- Each test independent: create its own data through the API (`request` fixture) rather than
  depending on other tests. Add `playwright/.auth` to `.gitignore`.
- Mock third parties with `page.route("**/api.stripe.com/**", ...)`; keep your own backend real.
- Debug: `npx playwright test --ui`, `--debug`, `npx playwright show-trace trace.zip`.
- Keep E2E few (critical journeys). Everything else belongs in component or API tests.
- Python projects: `pytest-playwright` offers the same API with `page` fixtures.

## 5. Zod schema tests

```ts
import { z } from "zod";

const SignupIn = z.strictObject({ email: z.email(), age: z.int().min(13) });

it.each([
  [{ email: "a@b.co", age: 13 }, true],
  [{ email: "nope", age: 20 }, false],
  [{ email: "a@b.co", age: 12 }, false],
  [{ email: "a@b.co", age: 20, admin: true }, false],   // strictObject rejects unknown keys
])("validates %o -> %s", (input, ok) => {
  expect(SignupIn.safeParse(input).success).toBe(ok);
});
```

Sources:
- https://vitest.dev/guide/
- https://vitest.dev/guide/browser/
- https://vitest.dev/guide/projects
- https://vitest.dev/guide/mocking
- https://github.com/vitest-dev/vitest/releases/tag/v5.0.0
- https://testing-library.com/docs/queries/about#priority
- https://testing-library.com/docs/user-event/intro
- https://kentcdodds.com/blog/common-mistakes-with-react-testing-library
- https://tanstack.com/query/latest/docs/framework/react/guides/testing
- https://playwright.dev/docs/best-practices
- https://playwright.dev/docs/auth
- https://playwright.dev/docs/test-assertions
- https://nextjs.org/docs/app/guides/testing
- https://zod.dev/v4
