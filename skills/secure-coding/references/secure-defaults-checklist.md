# Secure defaults checklist (mapped to OWASP ASVS 5.0)

ASVS 5.0.0 (released May 2025) has 17 chapters. Cite requirements with the version prefix (`v5.0.0-1.2.5`), because IDs changed from 4.x. Levels: L1 is the baseline for every internet-facing app, L2 applies to apps handling sensitive data or business logic (most SaaS), and L3 is for high-assurance systems.

Use this file as the pre-merge and pre-release gate. Each item is checkable. Mark N/A explicitly rather than skipping it.

## V1 Encoding and Sanitization
- [ ] All SQL uses bound parameters (`select()`, `text(":p")`, `$queryRaw` tagged templates). Dynamic identifiers go through an allowlist.
- [ ] No `shell=True`, `os.system`, `exec(string)`, or `eval` on any non-constant input.
- [ ] HTML output is auto-escaped (React, Jinja2 `autoescape`). Every raw-HTML sink is sanitized (DOMPurify / nh3).
- [ ] No `pickle`/`yaml.load`/`torch.load(weights_only=False)` on untrusted data. XML uses `defusedxml`.
- [ ] CSV exports neutralize formula prefixes.

## V2 Validation and Business Logic
- [ ] Every external input is parsed by a pydantic v2 / zod v4 schema with `extra="forbid"` / `z.strictObject`, plus bounds on length, range, and count.
- [ ] Server recomputes prices, totals, and permissions, and never trusts client-computed values.
- [ ] Business limits are enforced: rate limits per account and IP on auth/OTP/expensive operations, idempotency keys on payments, and anti-automation on signup.
- [ ] Multi-step flows enforce step order server-side.

## V3 Web Frontend Security
- [ ] CSP with nonces or hashes, and no `'unsafe-inline'`/`'unsafe-eval'` in `script-src` in prod.
- [ ] HSTS, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, and `frame-ancestors 'none'` (or an explicit list).
- [ ] Cookies are `Secure; HttpOnly; SameSite=Lax|Strict`, with the `__Host-` prefix for session cookies.
- [ ] CSRF protection for cookie-authenticated unsafe methods. GET has no side effects.
- [ ] User-supplied URLs are restricted to `http(s):`. No tokens or PII in `localStorage`.
- [ ] Third-party scripts are minimized and protected with SRI or self-hosted.

## V4 API and Web Service
- [ ] CORS uses an explicit origin allowlist. No wildcard with credentials. No `null` origin.
- [ ] Correct `Content-Type` on responses. Request `Content-Type` is checked (reject unexpected types).
- [ ] Request body size, JSON depth, pagination `limit`, and upload size are capped.
- [ ] OpenAPI docs disabled or authenticated in prod. GraphQL (if any) has depth/cost limits and introspection off in prod.
- [ ] Webhooks verify signatures over the raw body (HMAC, `compare_digest`) and reject stale timestamps.

## V5 File Handling
- [ ] Uploads have a size limit, type sniffing by magic bytes, and a server-generated filename, and are stored outside the web root or in object storage.
- [ ] User-influenced paths are resolved and checked with `is_relative_to(base)`.
- [ ] Archive extraction uses `tarfile` `filter="data"`, and zip members are checked.
- [ ] Downloads of user content use `Content-Disposition: attachment` or a separate origin. SVG/HTML uploads are sanitized or rejected.

## V6 Authentication
- [ ] Passwords are hashed with Argon2id (pwdlib `PasswordHash.recommended()`), with rehash on login when params change.
- [ ] Minimum length 8 (15 if passwords are the only factor), at least 64 characters allowed, no composition rules, and a breached-password check.
- [ ] MFA available, and required for admins. Prefer passkeys/WebAuthn.
- [ ] Generic auth errors, equal timing for unknown users, and throttling without trivial account-lockout DoS.
- [ ] Password reset tokens are single-use, random (`secrets.token_urlsafe(32)`), short-lived, and stored hashed.

## V7 Session Management
- [ ] Session ids are random, server-side, and rotated on login and privilege change.
- [ ] Idle and absolute timeouts. Logout invalidates server-side.
- [ ] "Log out other sessions" is available after a password change.

## V8 Authorization
- [ ] Deny by default: routers require auth unless explicitly public.
- [ ] Object-level checks on every read and write (scoped queries in a shared dependency). Tests exist for cross-user/tenant access returning 404/403.
- [ ] Function-level checks for admin operations. Roles and tenant come from the server-side session or token, never from the body.
- [ ] Multi-tenant data has a tenant filter at the query layer (RLS / `with_loader_criteria`).

## V9 Self-contained Tokens
- [ ] JWT verification pins `algorithms`, checks `iss`, `aud`, `exp` (required claims), and fetches keys only from the configured JWKS.
- [ ] Access tokens last 15 minutes or less. Refresh tokens rotate with reuse detection.
- [ ] No sensitive data in JWT payloads.

## V10 OAuth and OIDC
- [ ] Authorization Code + PKCE (S256). No implicit flow and no ROPC.
- [ ] `state` and `nonce` are validated. Redirect URIs are registered exactly.
- [ ] Tokens are kept server-side (BFF) for browser apps.
- [ ] Resource servers validate the audience. No token passthrough to downstream APIs.

## V11 Cryptography
- [ ] Use only vetted libraries (`cryptography`, Web Crypto). AEAD ciphers (AES-GCM, ChaCha20-Poly1305). No ECB and no custom crypto.
- [ ] Randomness comes from `secrets` / `crypto.getRandomValues`, never `random` / `Math.random`.
- [ ] Constant-time comparison for secrets and MACs (`hmac.compare_digest`).
- [ ] Keys have ids and a rotation path, and are stored in a KMS/secret manager.

## V12 Secure Communication
- [ ] TLS 1.2+ (prefer 1.3) on all external and internal hops, including DB and cache.
- [ ] No `verify=False` / `NODE_TLS_REJECT_UNAUTHORIZED=0` anywhere, including tests that reach real hosts.
- [ ] HSTS enabled. HTTP redirects to HTTPS.

## V13 Configuration
- [ ] Secrets come from env/secret manager via `pydantic-settings` `SecretStr`. `.env*` is gitignored. gitleaks runs in pre-commit and CI, and push protection is on.
- [ ] Debug mode off and default credentials removed in prod. Error pages are generic.
- [ ] Containers run as non-root, with pinned base image digests and minimal packages.
- [ ] Dependencies: committed lockfile, frozen installs, cooldown (`exclude-newer`, `minimumReleaseAge`, `min-release-age`), CI audit (`pip-audit` / `uv audit` / `pnpm audit`), Renovate/Dependabot.
- [ ] CI: actions pinned by SHA, `permissions: contents: read` by default, no `pull_request_target` with untrusted checkout, and no `${{ }}` interpolation of untrusted input in `run:`.
- [ ] No `NEXT_PUBLIC_`/`VITE_`/`PUBLIC_` variable holds a secret.

## V14 Data Protection
- [ ] Inventory of PII and sensitive fields, encrypted at rest where required, with a retention period defined.
- [ ] `Cache-Control: no-store` on authenticated responses with sensitive data.
- [ ] No secrets or PII in URLs (query strings end up in logs and Referer).
- [ ] Data sent to LLM providers and analytics is minimized and redacted.

## V15 Secure Coding and Architecture
- [ ] Threat model written for features touching money, auth, PII, file handling, or LLM agents.
- [ ] Outbound fetches of user-influenced URLs go through one SSRF-guarded function.
- [ ] Every external call has timeouts. Resources are released on error. Concurrency-sensitive operations (balances, inventory) use DB transactions/locks.
- [ ] Dangerous functionality (code execution, template rendering of user content, admin tools) is isolated and documented.
- [ ] LLM features: least-privilege tools, human approval for side effects, output treated as untrusted, and per-user token/cost limits (OWASP LLM Top 10 2025).

## V16 Security Logging and Error Handling
- [ ] Logged events include auth success/failure, authz denial, validation failures at boundaries, admin actions, and secret/key usage, each with user id, request id, IP, and outcome.
- [ ] No passwords, tokens, cookies, API keys, or full PII in logs. A redaction processor is in place as a backstop.
- [ ] Errors return RFC 9457 problem details with no stack traces, SQL, or internal hostnames.
- [ ] Fail closed: an exception in authN/authZ/validation denies.
- [ ] Logs are shipped off-host, with alerts for brute force and authz-denial spikes.

## V17 WebRTC
- [ ] (Only if used) TURN credentials are short-lived and scoped. Media is encrypted (DTLS-SRTP). Signaling is authenticated.

## Release gate (minimum for any internet-facing change)

```bash
# Python
uv sync --locked
uv run ruff check --select S .            # flake8-bandit rules (S) in ruff
uvx pip-audit -r <(uv export --format requirements.txt --no-hashes --no-emit-project)
gitleaks git --redact .

# TypeScript
pnpm install --frozen-lockfile
pnpm audit --prod --audit-level high
pnpm exec eslint .                         # include eslint-plugin-react (jsx-no-script-url) / security plugins
```

`ruff` rule set `S` (flake8-bandit) catches `subprocess` with `shell=True`, `pickle`, `yaml.load`, hard-coded passwords, `verify=False`, and `random` for security. Enable it in `pyproject.toml`: `[tool.ruff.lint] extend-select = ["S"]`, with `per-file-ignores = { "tests/**" = ["S101"] }` to allow `assert` in tests.

## Sources

- https://owasp.org/www-project-application-security-verification-standard/
- https://github.com/OWASP/ASVS/tree/master/5.0/en
- https://top10.owasp.org/2025
- https://genai.owasp.org/llm-top-10/
- https://docs.astral.sh/ruff/rules/#flake8-bandit-s
- https://cheatsheetseries.owasp.org/IndexASVS.html
