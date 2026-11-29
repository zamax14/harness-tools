# Tailwind CSS v4 (CSS-first configuration)

Tailwind v4 (4.0 Jan 2025; 4.3 current in late 2026) replaces `tailwind.config.js` with
configuration in CSS. The Oxide engine detects source files automatically. Requires modern
browsers (Safari 16.4+, Chrome 111+, Firefox 128+) because it uses cascade layers,
`@property`, and `color-mix()`.

## Setup

```bash
pnpm add tailwindcss @tailwindcss/vite        # Vite, Astro
pnpm add tailwindcss @tailwindcss/postcss     # Next.js (PostCSS)
```

```ts
// vite.config.ts
import tailwindcss from "@tailwindcss/vite";
export default defineConfig({ plugins: [react(), tailwindcss()] });
```

```js
// postcss.config.mjs (Next.js)
export default { plugins: { "@tailwindcss/postcss": {} } };
```

```css
/* app.css - the whole "config" */
@import "tailwindcss";
```

No `@tailwind base/components/utilities` directives, no `content` array, no `autoprefixer`
(built in).

## Theme with `@theme`

Theme variables are CSS custom properties that also generate utilities.

```css
@import "tailwindcss";

@theme {
  --font-sans: "Inter Variable", ui-sans-serif, system-ui, sans-serif;
  --color-brand-50: oklch(0.97 0.02 250);
  --color-brand-500: oklch(0.62 0.19 250);
  --color-brand-900: oklch(0.30 0.10 250);
  --breakpoint-3xl: 120rem;
  --radius-card: 0.75rem;
  --animate-fade-in: fade-in 0.2s ease-out;

  @keyframes fade-in { from { opacity: 0; } to { opacity: 1; } }
}
```

This yields `bg-brand-500`, `text-brand-900`, `font-sans`, `3xl:` variant, `rounded-card`,
`animate-fade-in`, and exposes `var(--color-brand-500)` for plain CSS.

- Namespaces: `--color-*`, `--font-*`, `--text-*`, `--spacing`, `--breakpoint-*`, `--radius-*`,
  `--shadow-*`, `--animate-*`, `--ease-*`, ...
- Replace a namespace entirely: `--color-*: initial;` then define your palette.
- `@theme inline { --font-sans: var(--font-inter); }` when the value references another variable
  (e.g. `next/font` variables), so utilities use the resolved value.
- Spacing is one variable (`--spacing: 0.25rem`); `p-7`, `mt-13` work for any integer.

## Dark mode

Default: `dark:` follows `prefers-color-scheme`. For a class toggle:

```css
@custom-variant dark (&:where(.dark, .dark *));
```

Theming via semantic tokens (preferred for multi-theme apps):

```css
@theme {
  --color-surface: var(--surface);
  --color-fg: var(--fg);
}
:root { --surface: oklch(0.99 0 0); --fg: oklch(0.2 0 0); }
.dark { --surface: oklch(0.18 0 0); --fg: oklch(0.95 0 0); }
```

Then use `bg-surface text-fg` everywhere instead of pairs of `bg-white dark:bg-zinc-900`.

## Custom utilities and variants

```css
@utility content-auto { content-visibility: auto; }

@utility scrollbar-hidden {
  scrollbar-width: none;
  &::-webkit-scrollbar { display: none; }
}

@custom-variant hocus (&:hover, &:focus-visible);
```

`@utility` replaces `@layer utilities { ... }` from v3 and makes the class work with variants
(`md:content-auto`). Use `@layer components` sparingly; prefer React components for reuse.

## Sources and plugins

```css
@source "../node_modules/@acme/ui";       /* scan a package that is gitignored/outside */
@source not "./legacy";                    /* exclude */
@plugin "@tailwindcss/typography";         /* JS plugins still work */
@config "./tailwind.config.js";            /* legacy JS config, migration only */
```

Classes must exist as complete strings in source. Never build them dynamically:

```tsx
// Bad: `bg-${color}-500` is never generated
<div className={`bg-${color}-500`} />

// Good: map to full class names
const bg = { red: "bg-red-500", green: "bg-green-500" } as const;
<div className={bg[color]} />
```

## Notable v4 utilities

- Container queries built in: `@container` on parent, `@sm:`/`@lg:` on children.
- `not-*`, `in-*`, `nth-*`, `inert:`, `starting:` (for `@starting-style` enter transitions),
  `open:` (also for popovers), `field-sizing-content`, 3D transforms (`rotate-x-*`,
  `perspective-*`), `inset-shadow-*`, `bg-linear-*`/`bg-radial`/`bg-conic` gradients.
- Logical properties utilities (`ps-*`, `pe-*`, `ms-*`, inline/block insets) for RTL support.
- Arbitrary values `w-[37rem]`; CSS variable shorthand `bg-(--brand)` (v3 was `bg-[--brand]`).

## v3 -> v4 migration notes

Run `npx @tailwindcss/upgrade` on a clean branch, then review:

| v3 | v4 |
|----|----|
| `@tailwind base; ...` | `@import "tailwindcss";` |
| `tailwind.config.js` theme.extend | `@theme { ... }` |
| `shadow-sm` / `shadow` | `shadow-xs` / `shadow-sm` (scale shifted; same for `rounded-*`, `blur-*`) |
| `ring` (3px default) | `ring` is 1px; use `ring-3` |
| `outline-none` | `outline-hidden` (`outline-none` now sets `outline-style: none`) |
| default border color gray-200 | `currentColor` - set color explicitly (`border-gray-200`) |
| `bg-opacity-50` | `bg-black/50` |
| `!flex` (important prefix) | `flex!` (suffix) |
| `bg-[--var]` | `bg-(--var)` |
| `@layer utilities { .x {} }` | `@utility x {}` |
| hover applies on touch | `hover:` only on devices that support hover (`@media (hover: hover)`) |

## Conventions

- `cn()` helper for conditional classes and overrides:

```ts
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));
```

- Variant APIs with `cva` (class-variance-authority) or `tailwind-variants` for components with
  many variants.
- Sort classes with `prettier-plugin-tailwindcss` (or Biome's `useSortedClasses` nursery rule).
- Use `@apply` only inside `@utility` or for styling third-party markup; it is not a reuse
  mechanism - components are.

Sources:
- https://tailwindcss.com/blog/tailwindcss-v4
- https://tailwindcss.com/blog/tailwindcss-v4-3
- https://tailwindcss.com/docs/installation/using-vite
- https://tailwindcss.com/docs/theme
- https://tailwindcss.com/docs/dark-mode
- https://tailwindcss.com/docs/adding-custom-styles
- https://tailwindcss.com/docs/upgrade-guide
- https://tailwindcss.com/docs/detecting-classes-in-source-files
