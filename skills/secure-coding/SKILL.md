---
description: Secure coding for Python/FastAPI and TS/React, based on OWASP Top 10:2025, ASVS 5.0 and the OWASP LLM Top 10. Covers validation, injection, authN/authZ, JWT, secrets, CORS/CSRF/XSS, SSRF, supply chain and prompt injection. Use when writing auth, endpoints, file/URL/shell handling, deps, LLM tools, or reviewing security.
---

# Secure coding

Default stance: deny by default, validate at every trust boundary, least privilege, fail closed.
Treat every value from a request, file, env, DB row written by users, third-party API, or LLM output as untrusted.

## Core rules

- **Validate at the boundary, with a schema.** Parse every external input into a pydantic v2 model / zod v4 schema with types, lengths, ranges and `extra="forbid"` / `z.strictObject`. Do not hand-validate dicts, because an unchecked field becomes a mass-assignment bug.
- **Authorize every object, not just every route.** Load resources scoped to the caller (`WHERE owner_id = :uid`) in a dependency. Never trust an id from the client alone, because IDOR is the top category (A01).
- **Never build queries, shell commands, or paths by string concatenation.** Use bound parameters (`select()`, `text()` with `:name`), `subprocess.run([...])` without `shell=True`, and `Path.resolve().is_relative_to(base)`.
- **Never deserialize untrusted data with `pickle`, `yaml.load`, `torch.load(weights_only=False)`, or `eval`.** Use JSON, `yaml.safe_load`, `torch.load(..., weights_only=True)` or safetensors.
- **Hash passwords with Argon2id** (`pwdlib[argon2]`, `PasswordHash.recommended()`). Never use SHA-*/MD5 or home-made salting.
- **Pin JWT algorithms and check claims.** Pass `algorithms=["RS256"]` (or one HS alg), `audience`, `issuer`, and `options={"require": ["exp","iss","aud","sub"]}`. Never read the alg from the token header.
- **Keep secrets out of code, git, logs, and the browser bundle.** Load them with `pydantic-settings` + `SecretStr`. Run gitleaks in pre-commit and CI. Rotate a secret the moment it leaks, because deleting the commit does not revoke it.
- **Use explicit CORS allowlists.** Never combine `allow_origins=["*"]` with credentials. Cookie auth needs `SameSite=Lax|Strict` + `Secure` + `HttpOnly`, plus CSRF tokens for state-changing requests.
- **Let React escape your output.** Every `dangerouslySetInnerHTML` needs DOMPurify. Reject `javascript:` URLs in `href`/`src`. Ship a CSP.
- **Fetch user-supplied URLs only through an SSRF guard** that checks the scheme, uses a host allowlist, resolves the host and rejects private/link-local/metadata IPs, and disables or re-checks redirects.
- **Lock and audit dependencies.** Commit `uv.lock` / `pnpm-lock.yaml`, install with `--frozen` / `--frozen-lockfile`, add a release cooldown, run `pip-audit`/`uv audit`/`pnpm audit` in CI, and pin GitHub Actions to commit SHAs.
- **Treat LLM output as untrusted user input.** Never pipe it into SQL, shell, `eval`, HTML, or tool calls with side effects without validation and, for destructive actions, a human approval step.
- **Fail closed, and send internals to the log rather than the response.** An exception in an auth check must deny. Return RFC 9457 problem details without stack traces (A10).
- **Log security events, never secrets or PII.** Log login success/failure, authz denials, and admin actions with a correlation id, but never tokens, passwords, or full card/ID numbers (A09).
- **Every security fix ships with a regression test** that reproduces the exploit (see `testing`).

## Decision tables

| Need | Default | Deviate when |
|---|---|---|
| Browser app auth | Server session cookie (`HttpOnly; Secure; SameSite=Lax`) or BFF | Pure API for third parties: OAuth2 bearer tokens |
| Third-party / SSO login | OIDC Authorization Code + PKCE via a vetted library (Authlib, Auth.js) | Never implicit flow; never ROPC |
| Service-to-service | OAuth2 client credentials or mTLS | Internal-only: short-lived signed JWT, audience-scoped |
| JWT signing | Asymmetric (RS256/ES256/EdDSA) with JWKS + `kid` | Single service issues and verifies: HS256 with a 32+ byte random key |
| Token storage in browser | HttpOnly cookie | Never `localStorage` for long-lived tokens |
| Password hashing | Argon2id (pwdlib) | Legacy bcrypt hashes: verify then rehash on login |
| HTML from users | Render as text | Rich text needed: Markdown -> sanitized HTML (DOMPurify / nh3) |
| Raw SQL | SQLAlchemy `select()` / Prisma query API | `text()` / `$queryRaw` tagged template with bound params only |
| Run a program | `subprocess.run([exe, arg], check=True, timeout=...)` | Never `shell=True` with any non-constant part |
| Config secrets | Env vars / secret manager -> `SecretStr` | Local dev: `.env` (gitignored) + `.env.example` committed |
| Fetch user URL | Allowlist of hosts | Open fetch needed: full SSRF guard + egress proxy |
| LLM tool with side effects | Read-only tools by default | Writes: scoped creds + human-in-the-loop confirmation |

## Review procedure

1. Map the trust boundaries: HTTP, queues, files, env, LLM, and third-party webhooks.
2. For each boundary, confirm schema validation, authN, object-level authZ, rate limiting, and size limits.
3. Grep for sinks: `text(`, `execute(`, `shell=True`, `os.system`, `eval(`, `pickle`, `yaml.load(`, `dangerouslySetInnerHTML`, `innerHTML`, `httpx.get(`/`fetch(` with user URLs, `open(` with user paths, `verify=False`, `jwt.decode(`, `allow_origins`.
4. Check secrets (`gitleaks git`), dependencies (`pip-audit`, `pnpm audit`), and headers/CSP.
5. Check `${CLAUDE_SKILL_DIR}/references/secure-defaults-checklist.md` before shipping.

## References

- `${CLAUDE_SKILL_DIR}/references/owasp-top10-2025.md`: read when mapping a review or threat model to OWASP Top 10:2025 categories, with concrete checks per stack.
- `${CLAUDE_SKILL_DIR}/references/input-validation-and-injection.md`: read when handling request bodies, SQL, shell commands, file paths, uploads, or deserialization.
- `${CLAUDE_SKILL_DIR}/references/authn-authz.md`: read when implementing login, OAuth2/OIDC, JWT, sessions, password storage, or per-object permissions.
- `${CLAUDE_SKILL_DIR}/references/secrets.md`: read when adding config, API keys, `.env` files, or responding to a leaked secret.
- `${CLAUDE_SKILL_DIR}/references/web-security.md`: read when configuring CORS, cookies/CSRF, rendering user content in React/Next, or setting CSP and security headers.
- `${CLAUDE_SKILL_DIR}/references/ssrf.md`: read when the server fetches a URL, webhook, image, or document that a user can influence.
- `${CLAUDE_SKILL_DIR}/references/supply-chain.md`: read when adding or updating dependencies, writing CI workflows, or publishing packages.
- `${CLAUDE_SKILL_DIR}/references/llm-security.md`: read when building LLM features, agents, RAG, MCP servers, or LangChain/LangGraph tools.
- `${CLAUDE_SKILL_DIR}/references/secure-defaults-checklist.md`: read before merging or releasing anything exposed to a network. This is the ASVS 5.0-mapped checklist.

## Related skills

- `testing`: regression tests per vulnerability, property-based fuzzing of parsers/validators.
- `errors-and-observability`: problem-details error responses, security logging without secrets/PII, correlation ids.
