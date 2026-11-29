# Component design, accessibility, performance

## Component API design

### Composition over configuration

```tsx
// Bad: prop explosion; every new need adds a prop
<Card title="Plan" subtitle="Monthly" icon={<Star />} footerText="Cancel anytime"
      showFooter actionLabel="Buy" onAction={buy} />

// Good: compound components / slots; callers compose what they need
<Card>
  <Card.Header>
    <Star aria-hidden /> <Card.Title>Plan</Card.Title>
  </Card.Header>
  <Card.Body>Monthly</Card.Body>
  <Card.Footer>
    <Button onClick={buy}>Buy</Button>
  </Card.Footer>
</Card>
```

Rules:
- Accept `children` (or named slot props like `icon`, `actions`) for content; accept data props
  for data.
- Extend native props and spread the rest onto the root element so `aria-*`, `data-*`, `id`,
  `className`, handlers work:

```tsx
type ButtonProps = React.ComponentProps<"button"> & { variant?: "primary" | "ghost" };

export function Button({ variant = "primary", className, ...props }: ButtonProps) {
  return <button type="button" className={cn(styles[variant], className)} {...props} />;
}
```

- `ref` is a normal prop in React 19 (`ComponentProps<"button">` includes it). Do not use
  `forwardRef` in new code.
- Variants as a string union (`variant: "primary" | "ghost"`), not boolean flags
  (`primary`, `ghost`, both true = ?).
- Controlled vs uncontrolled: support `value` + `onChange` (controlled) and `defaultValue`
  (uncontrolled) like native inputs; never both owning the same state.
- Name handlers `onX` in props, `handleX` inside the component.
- One component per file for exported components; small private helpers may share the file.
- Do not define components inside other components (new type every render -> remount, state
  loss). The compiler lint `static-components` flags this.
- Keep components small enough that their props tell the story; split when a component mixes
  data loading, state machine, and layout.

### Headless primitives

For dialogs, menus, comboboxes, tooltips, tabs: use a headless accessible library (Radix
Primitives, React Aria, Base UI, Ark) or shadcn/ui (copies Radix-based components into your
repo). Do not hand-roll focus trapping, roving tabindex, and ARIA for complex widgets.
For simple modals, the native `<dialog>` element with `showModal()` gives focus trapping,
`Escape` and backdrop for free.

## Accessibility basics (checkable)

| Rule | Check |
|------|-------|
| Use the right element | clickable thing that navigates = `<a href>`; performs action = `<button>`. No `<div onClick>`. |
| Every form control has a label | `<label htmlFor>` or wrapping `<label>`; placeholder is not a label. |
| Images | meaningful: `alt` describes; decorative: `alt=""`; icon-only buttons: `aria-label`. |
| Keyboard | everything operable with Tab/Shift+Tab/Enter/Space/Escape; no keyboard traps. |
| Focus visible | never `outline: none` without a replacement (`focus-visible:` styles). |
| Focus management | on route change and after opening/closing dialogs, move focus sensibly; return focus to the trigger on close. |
| Headings | one `<h1>` per page; no skipped levels used for styling. |
| Landmarks | `<header>`, `<nav>`, `<main>`, `<footer>`; one `<main>`. |
| Color | text contrast >= 4.5:1 (3:1 for large text, UI components); never color alone to convey state. |
| Errors | linked with `aria-describedby`, `aria-invalid`; announced with `role="alert"` or a live region. |
| Dynamic updates | status messages in `aria-live="polite"` region (toast, "Saved"). |
| Motion | respect `prefers-reduced-motion` (Tailwind `motion-safe:`/`motion-reduce:`). |
| Language | `<html lang="...">`. |

ARIA rule one: do not use ARIA if a native element does the job. Wrong ARIA is worse than none.

Tooling: `eslint-plugin-jsx-a11y` (or Biome `a11y` group), axe in tests
(`vitest-axe`/`@axe-core/playwright`), and keyboard-only manual pass before shipping a UI.
Testing Library queries by role (`getByRole("button", { name: "Save" })`) double as a11y checks
(see `testing` skill).

## Performance

### React Compiler (1.0, Oct 2025)

The compiler auto-memoizes components and hooks at build time (values, callbacks, JSX), making
most `useMemo`/`useCallback`/`React.memo` unnecessary. It requires code that follows the Rules
of React (pure render, no mutation of props/state).

Setup:
- Next.js 16: `reactCompiler: true` in `next.config.ts` + `babel-plugin-react-compiler`.
- Vite (`@vitejs/plugin-react` 6+): `@rolldown/plugin-babel` with `reactCompilerPreset()`:

```ts
// vite.config.ts
import { defineConfig } from "vite";
import react, { reactCompilerPreset } from "@vitejs/plugin-react";
import babel from "@rolldown/plugin-babel";

export default defineConfig({
  plugins: [react(), babel({ presets: [reactCompilerPreset()] })],
});
```

- Lint: `eslint-plugin-react-hooks` `recommended-latest` surfaces code the compiler must skip.
- Opt a component out temporarily with the `"use no memo"` directive; fix and remove it.
- Existing `useMemo`/`useCallback` can stay (the compiler preserves them); do not add new ones
  by habit.

### Without the compiler: memoize only when measured

1. Reproduce the slowness with production build + React DevTools Profiler / Performance tracks
   (React 19.2 adds React tracks in Chrome DevTools).
2. Fix structure first:
   - Move state down to the component that uses it.
   - Lift static content out via `children` so it does not re-render with the parent's state.
   - Split contexts; select narrowly from stores.
3. Then memoize: `React.memo` on the expensive child + stable props (`useCallback`/`useMemo`).
   Memo with an inline object/function prop is useless.

### Other levers

| Problem | Fix |
|---------|-----|
| Long lists (> ~200 rows) | virtualize (`@tanstack/react-virtual`) |
| Typing feels laggy because a heavy view re-renders | `useDeferredValue(query)` for the heavy part, or `startTransition` for the update |
| Big JS bundle | route-level code splitting (framework does it), `React.lazy` + `<Suspense>` for heavy widgets, Server Components for non-interactive UI |
| Slow first paint | server render, stream with Suspense, `next/image`/`<img loading="lazy" decoding="async" width height>` |
| Layout shift | reserve space: image `width`/`height`, skeletons sized like content |
| Expensive computation in render | memoize (compiler/`useMemo`), or move to server/worker |
| Re-fetching | TanStack Query `staleTime`, server caching (`use cache`) |

Measure Core Web Vitals (LCP, INP, CLS) with real-user data (`web-vitals`) rather than guessing.

## Error boundaries and Suspense placement

- Put `<Suspense>` around independent slow regions, with skeletons matching final layout. One
  boundary per page section, not per tiny component.
- Error Boundaries (class component or `react-error-boundary`) around the same regions, with a
  retry. In Next.js, `error.tsx` per segment.
- React 19 reports errors via `createRoot(el, { onCaughtError, onUncaughtError })` - hook them to
  your error tracker.

## Styling notes

- Default: Tailwind v4 (see `tailwind-v4.md`) with a `cn()` helper (`clsx` + `tailwind-merge`)
  for conditional and overridable classes.
- CSS Modules are a fine zero-runtime alternative. Avoid runtime CSS-in-JS (styled-components,
  Emotion) in RSC apps - it requires client components and adds runtime cost.

## Checklist

- [ ] Native props extended and spread; `ref` as a prop; variants as unions.
- [ ] No components defined inside components.
- [ ] Semantic elements, labeled controls, visible focus, keyboard operable.
- [ ] Complex widgets from an accessible primitive library.
- [ ] Compiler enabled, or memoization justified by a profile.
- [ ] Long lists virtualized; images sized.

Sources:
- https://react.dev/learn/react-compiler/introduction
- https://react.dev/learn/react-compiler/installation
- https://react.dev/blog/2025/10/07/react-compiler-1
- https://react.dev/reference/react/memo
- https://react.dev/reference/react/useDeferredValue
- https://react.dev/blog/2024/12/05/react-19
- https://nextjs.org/docs/app/api-reference/config/next-config-js/reactCompiler
- https://www.w3.org/WAI/ARIA/apg/
- https://www.w3.org/WAI/WCAG22/quickref/
- https://developer.mozilla.org/en-US/docs/Web/HTML/Element/dialog
