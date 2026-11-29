# Web security: CORS, CSRF, XSS, headers

## 1. CORS

CORS relaxes the browser's same-origin policy. It is **not** an access-control mechanism for your API, because curl ignores it. A misconfiguration lets malicious sites read authenticated responses.

```python
# BAD: reflects any origin with credentials -> any site can read user data
app.add_middleware(CORSMiddleware, allow_origin_regex=".*", allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

# GOOD: explicit list from settings, minimal methods/headers
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,          # ["https://app.example.com"]
    allow_credentials=True,                       # only if you use cookies/Authorization from browser
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    max_age=600,
)
```

- With `allow_credentials=True`, browsers reject `*` for origin, methods, and headers in credentialed requests, so list them explicitly.
- `allow_origin_regex` must be anchored and escaped: `r"^https://([a-z0-9-]+\.)?example\.com$"`. An unanchored `example.com` also matches `evil-example.com.attacker.io`.
- Never allow the `null` origin (sandboxed iframes and `file://` send it).
- Same-origin deployments (the Next.js app and API on one domain, or a reverse proxy) need no CORS at all. Prefer that.

## 2. CSRF

CSRF applies when the browser automatically attaches credentials (cookies, HTTP basic auth). APIs authenticated only with an `Authorization: Bearer` header that JS sets are not CSRF-prone. They are XSS-prone instead.

Defense layers for cookie-authenticated apps:
1. `SameSite=Lax` (or `Strict`) on the session cookie. This blocks cross-site POSTs in modern browsers, but not same-site attacks from a compromised subdomain, and `Lax` allows top-level GET navigation, so **GET must never change state**.
2. A CSRF token on every unsafe method (POST/PUT/PATCH/DELETE): the synchronizer token pattern, or a signed double-submit cookie.
3. Check the `Origin` header (or `Sec-Fetch-Site`) against an allowlist on unsafe methods.

```python
# Minimal Origin / Fetch-Metadata check as a FastAPI middleware (layer 3)
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

SAFE = {"GET", "HEAD", "OPTIONS"}

class OriginCheck(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method not in SAFE:
            site = request.headers.get("sec-fetch-site")
            origin = request.headers.get("origin")
            if site not in (None, "same-origin", "none") or (origin and origin not in settings.cors_origins):
                return JSONResponse({"title": "Forbidden"}, status_code=403,
                                    media_type="application/problem+json")
        return await call_next(request)
```

Signed double-submit token (layer 2): on login, set a non-HttpOnly cookie `csrf = HMAC(secret, session_id)`. The SPA reads it and sends it in `X-CSRF-Token`. The server recomputes the HMAC and compares it with `hmac.compare_digest`. Binding the token to the session prevents cookie-tossing attacks.

Framework notes:
- Next.js Server Actions accept only POST and compare `Origin` with `Host`. Configure `serverActions.allowedOrigins` behind proxies. Route Handlers get no automatic CSRF protection.
- Astro (4.9+) has `security.checkOrigin` (default `true`) for on-demand rendered pages.
- Django/Rails-style form apps: use the framework's built-in CSRF.

## 3. XSS in React / Next / Astro

React escapes text interpolation (`{value}`), which is the main defense. The remaining holes are listed below.

```tsx
// BAD 1: raw HTML
<div dangerouslySetInnerHTML={{ __html: comment.body }} />

// GOOD 1: sanitize with DOMPurify (or render Markdown to sanitized HTML on the server)
import DOMPurify from "dompurify";   // server side: "isomorphic-dompurify" or sanitize in a worker
<div dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(comment.body, { USE_PROFILES: { html: true } }) }} />

// BAD 2: user URLs. React 19 blocks `javascript:` in href (it throws), but data:, attacker
// domains, and non-React sinks (window.location = ...) still need a scheme check
<a href={user.website}>site</a>

// GOOD 2: allow only http(s)
function safeUrl(raw: string): string | undefined {
  try {
    const u = new URL(raw);
    return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : undefined;
  } catch { return undefined; }
}
<a href={safeUrl(user.website)} rel="noopener noreferrer" target="_blank">site</a>

// BAD 3: building DOM outside React
ref.current!.innerHTML = msg;            // also: insertAdjacentHTML, document.write, eval, new Function, setTimeout(string)
// GOOD 3
ref.current!.textContent = msg;

// BAD 4: user data into inline <script> (SSR state injection)
<script dangerouslySetInnerHTML={{ __html: `window.__STATE__=${JSON.stringify(state)}` }} />
// JSON.stringify does not escape </script>. Use framework data passing (RSC props, Astro define:vars)
// or escape: JSON.stringify(state).replace(/</g, "\\u003c")
```

- Spreading user objects into props (`<div {...userProps} />`) can inject `dangerouslySetInnerHTML` or `href`. Pick fields explicitly.
- Markdown renderers (`react-markdown`) are safe by default. Do not enable `rehype-raw` without `rehype-sanitize`.
- Astro: `set:html` is the raw-HTML sink and needs the same sanitization.
- Python-rendered HTML: Jinja2 with `autoescape=True`. Use `nh3` to sanitize user HTML (it replaces the deprecated `bleach`). Never `Markup(user_input)`.
- Trusted Types (`require-trusted-types-for 'script'` in CSP) makes DOM XSS sinks throw in Chromium-based browsers. Consider it for high-value apps.

## 4. Security headers and CSP

Set them at the edge (reverse proxy/CDN) or in the app. Baseline for an HTML app:

```text
Content-Security-Policy: default-src 'self'; script-src 'self' 'nonce-{RANDOM}' 'strict-dynamic'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self' https://api.example.com; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'
Strict-Transport-Security: max-age=63072000; includeSubDomains; preload
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
Cross-Origin-Opener-Policy: same-origin
```

- `frame-ancestors 'none'` replaces `X-Frame-Options: DENY` against clickjacking (send both for old browsers).
- Nonce-based CSP with `'strict-dynamic'` is the modern default. Never add `'unsafe-inline'` or `'unsafe-eval'` to `script-src`.
- Roll it out with `Content-Security-Policy-Report-Only` plus a `report-to` endpoint first, then enforce.
- JSON APIs: `Content-Type: application/json`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store` for authenticated data. CSP is irrelevant for pure JSON.

Next.js 16 nonce CSP goes in `proxy.ts` (the file convention formerly called `middleware.ts`):

```ts
// proxy.ts
import { NextResponse, type NextRequest } from "next/server";

export function proxy(request: NextRequest) {
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const isDev = process.env.NODE_ENV === "development";   // React dev needs 'unsafe-eval'
  const csp = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    `style-src 'self' 'nonce-${nonce}'`,
    "img-src 'self' blob: data:",
    "object-src 'none'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
    "form-action 'self'",
    "upgrade-insecure-requests",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);   // Next reads the nonce from the request header
  const res = NextResponse.next({ request: { headers } });
  res.headers.set("Content-Security-Policy", csp);
  return res;
}
```

A nonce CSP makes every page dynamically rendered. Static optimization, ISR, and PPR are lost. For static sites, use `experimental.sri` (hash-based) with a CSP set in `next.config` `headers()`. Read the nonce with `(await headers()).get("x-nonce")` and pass it to `<Script nonce>`.

FastAPI middleware for headers:

```python
@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response
```

## 5. Other browser-side issues

- **Open redirects**: `?next=` must be a relative path that starts with `/` but not `//` or `/\`. Otherwise use an allowlist of hosts.
- **postMessage**: always check `event.origin` and pass an explicit `targetOrigin` (never `"*"`) when sending data.
- **Tabnabbing**: `target="_blank"` implies `noopener` in modern browsers. Keep `rel="noopener noreferrer"` for user links.
- **localStorage**: anything stored there is readable by any XSS. Never store tokens or PII in it.
- **Third-party scripts**: every analytics tag runs with full page privileges. Self-host or use SRI. Restrict them with CSP.
- **Clickjacking of sensitive actions**: use `frame-ancestors`, and re-authenticate for destructive actions.

## Checklist

- [ ] CORS origins are explicit, anchored, and per-environment. No reflection with credentials.
- [ ] Cookies are `HttpOnly; Secure; SameSite=Lax` (+ `__Host-` prefix). GET is side-effect-free.
- [ ] Cookie auth has a CSRF token plus an Origin/Fetch-Metadata check on unsafe methods.
- [ ] Every `dangerouslySetInnerHTML` / `set:html` / `innerHTML` is sanitized or removed.
- [ ] User URLs are scheme-checked (http/https only).
- [ ] CSP with nonces, HSTS, nosniff, Referrer-Policy, and frame-ancestors are set and tested with a scanner (Mozilla HTTP Observatory).

## Sources

- https://fastapi.tiangolo.com/tutorial/cors/
- https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CORS
- https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html
- https://react.dev/reference/react-dom/components/common#dangerously-setting-the-inner-html
- https://github.com/cure53/DOMPurify
- https://nextjs.org/docs/app/guides/content-security-policy
- https://nextjs.org/docs/app/guides/data-security
- https://docs.astro.build/en/reference/configuration-reference/#securitycheckorigin
- https://nh3.readthedocs.io/
- https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CSP
