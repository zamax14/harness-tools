// Vitest 5 config template for a React + TS project (Vite-based: Vite, Astro islands, TanStack).
// Install: pnpm add -D vitest @vitejs/plugin-react jsdom @testing-library/react
//          @testing-library/user-event @testing-library/jest-dom msw @vitest/coverage-v8
// Next.js: same file; Vitest cannot render async Server Components, test those with Playwright.
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  test: {
    restoreMocks: true, // restore vi.spyOn originals; call history is already cleared by default in v5
    unstubEnvs: true,
    unstubGlobals: true,
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.stories.tsx", "src/**/*.d.ts", "src/**/*.test.{ts,tsx}"],
      thresholds: { lines: 80, branches: 75 },
    },
    projects: [
      {
        extends: true, // inherit plugins + root options (default for inline projects in v5)
        test: {
          name: "unit",
          include: ["src/**/*.test.ts"],
          environment: "node",
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          include: ["src/**/*.test.tsx"],
          environment: "jsdom",
          setupFiles: ["./vitest.setup.ts"], // import "@testing-library/jest-dom/vitest" + MSW server
        },
      },
    ],
  },
});
