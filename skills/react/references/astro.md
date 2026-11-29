# Astro 6 with React islands

Astro renders `.astro` components to HTML on the server (at build time or per request) and
ships **zero JavaScript by default**. Interactive components from React (or other frameworks)
hydrate only where you add a `client:*` directive: an "island".

Astro 6 (2026): Node 22+, Vite 7, Zod 4 (`import { z } from "astro/zod"`), redesigned dev
server running the production runtime via Vite's Environment API, built-in Fonts API, stable
Live Content Collections, stable CSP (`security: { csp: true }`).

## When Astro, when Next

| Choose Astro | Choose Next.js |
|---|---|
| content sites: docs, blogs, marketing, portfolios, catalogs | application UIs: dashboards, authenticated apps |
| mostly static, a few interactive widgets | most of the page is interactive and stateful |
| want framework freedom per island | all-in on React with RSC and Server Actions |

## Setup

```bash
pnpm create astro@latest
pnpm astro add react        # @astrojs/react + config
pnpm astro add tailwind     # Tailwind v4 via @tailwindcss/vite
```

```ts
// astro.config.mjs
import { defineConfig } from "astro/config";
import react from "@astrojs/react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  integrations: [react()],
  vite: { plugins: [tailwindcss()] },
  // output: "static" (default). Add an adapter (node, vercel, cloudflare, netlify)
  // to render pages on demand.
});
```

## Islands and client directives

```astro
---
// src/pages/index.astro - frontmatter runs on the server only
import Layout from "../layouts/Layout.astro";
import Hero from "../components/Hero.astro";           // static HTML, no JS
import SearchBox from "../components/SearchBox.tsx";   // React
import Newsletter from "../components/Newsletter.tsx";
import Chart from "../components/Chart.tsx";

const stats = await fetch("https://api.example.com/stats").then((r) => r.json());
---
<Layout title="Home">
  <Hero />
  <SearchBox client:load />                       <!-- needed immediately -->
  <Chart client:visible data={stats} />           <!-- hydrate when scrolled into view -->
  <Newsletter client:idle />                      <!-- after page is idle -->
</Layout>
```

| Directive | Hydrates | Use for |
|-----------|----------|---------|
| none | never (static HTML) | anything non-interactive - default |
| `client:load` | immediately on page load | above-the-fold critical interaction |
| `client:idle` | when the main thread is idle (`requestIdleCallback`) | lower-priority widgets |
| `client:visible` | when entering viewport (`IntersectionObserver`; `{rootMargin}` option) | below-the-fold widgets, charts |
| `client:media="(max-width: 768px)"` | when media query matches | mobile-only menus |
| `client:only="react"` | client-render only, no SSR | components that cannot run on the server (window access) |

Rules:
- Default to no directive. Add the laziest directive that still works.
- Props passed to islands must be serializable (no functions). Pass data, not callbacks.
- Islands are isolated React roots: React Context does not cross islands. Share state between
  islands with nanostores (`@nanostores/react`) or a tiny Zustand store, or merge the islands
  into one component.
- `.astro` components cannot be used inside React components, but you can pass them as
  children/slots to a React island: `<ReactCard client:visible><AstroIcon slot="icon" /></ReactCard>`
  (named slots arrive as camelCase props).
- Use plain `<script>` tags in `.astro` for tiny interactions (toggle a class) instead of a
  React island; Astro bundles and dedupes them.

## Server islands

Defer a dynamic, per-request component so the rest of the page can be cached/static:

```astro
<UserMenu server:defer>
  <AvatarSkeleton slot="fallback" />
</UserMenu>
```

The page shell is served immediately (cacheable); `UserMenu` is rendered on the server in a
separate request and swapped in. Requires an adapter (on-demand rendering). Props must be
serializable and are part of an encrypted URL - keep them small.

## Rendering modes

- `output: "static"` (default): all pages prerendered at build. Opt a page into on-demand
  rendering with `export const prerender = false` (needs an adapter).
- `output: "server"`: on-demand by default; opt pages into prerendering with
  `export const prerender = true`.

## Content collections

```ts
// src/content.config.ts
import { defineCollection } from "astro:content";
import { glob } from "astro/loaders";
import { z } from "astro/zod";

const blog = defineCollection({
  loader: glob({ pattern: "**/*.{md,mdx}", base: "./src/content/blog" }),
  schema: z.object({
    title: z.string(),
    pubDate: z.coerce.date(),
    draft: z.boolean().default(false),
    tags: z.array(z.string()).default([]),
  }),
});

export const collections = { blog };
```

```astro
---
import { getCollection, render } from "astro:content";
export async function getStaticPaths() {
  const posts = await getCollection("blog", ({ data }) => !data.draft);
  return posts.map((post) => ({ params: { slug: post.id }, props: { post } }));
}
const { post } = Astro.props;
const { Content } = await render(post);
---
<article><h1>{post.data.title}</h1><Content /></article>
```

- Frontmatter is validated at build: bad content fails the build, not the page.
- Live collections (`defineLiveCollection`, `getLiveEntry`) fetch at request time for data that
  changes without rebuilds (CMS, inventory).

## Other built-ins worth using

- Astro Actions (`astro:actions`) for type-safe server functions with Zod input validation,
  callable from forms and islands.
- `astro:env` for typed, validated env vars (`envField.string({ context: "server", access: "secret" })`).
- `<Image />`/`<Picture />` from `astro:assets` for optimized images; `<Font />` for fonts.
- View transitions: `<ClientRouter />` from `astro:transitions` for SPA-like navigation.
- Sessions (`Astro.session`) for server-side per-user state with an adapter.

## Pitfalls

- `window`/`document` in a React island's render breaks SSR - guard in effects or use
  `client:only`.
- Large islands with `client:load` everywhere recreate an SPA without its benefits. Measure JS
  shipped (`astro build` output) and keep islands small.
- Type-checking `.astro` files uses `astro check` (needs the TS 6.x API; not supported by TS 7.0
  yet).

Sources:
- https://astro.build/blog/astro-6/
- https://docs.astro.build/en/concepts/islands/
- https://docs.astro.build/en/reference/directives-reference/
- https://docs.astro.build/en/guides/server-islands/
- https://docs.astro.build/en/guides/content-collections/
- https://docs.astro.build/en/guides/integrations-guide/react/
- https://docs.astro.build/en/guides/actions/
- https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/
