# OWASP Top 10:2025 applied to Python/FastAPI and TS/React

This file covers the 2025 edition. Compared with 2021, it adds **A03 Software Supply Chain Failures**, which widens the old "Vulnerable and Outdated Components". It also adds **A10 Mishandling of Exceptional Conditions**. SSRF (the old A10:2021) is now folded into A01 Broken Access Control. Security Misconfiguration moved up to A02.

Use the category IDs with the year suffix (`A01:2025`) in reviews, because the numbers changed between editions.

| ID | Name | One-line check |
|---|---|---|
| A01:2025 | Broken Access Control | Every object load is scoped to the caller; deny by default; SSRF guarded |
| A02:2025 | Security Misconfiguration | Debug off, docs gated, headers set, least-privileged defaults |
| A03:2025 | Software Supply Chain Failures | Lockfile committed, frozen installs, audits, cooldown, SHA-pinned CI |
| A04:2025 | Cryptographic Failures | TLS everywhere, Argon2id, no home-made crypto, `secrets` module |
| A05:2025 | Injection | Bound params, no `shell=True`, escaped output, safe deserialization |
| A06:2025 | Insecure Design | Threat model, rate limits, business-logic limits, abuse cases tested |
| A07:2025 | Authentication Failures | Vetted IdP/library, MFA, lockout/throttle, session rotation |
| A08:2025 | Software or Data Integrity Failures | Signed artifacts, no untrusted pickle, webhook signatures verified |
| A09:2025 | Security Logging and Alerting Failures | Security events logged with ids, alerts exist, no secrets in logs |
| A10:2025 | Mishandling of Exceptional Conditions | Fail closed, no leaked stack traces, resource cleanup on error |

## A01:2025 Broken Access Control

Typical bugs: IDOR (`/invoices/{id}` returns anyone's invoice), missing function-level checks on admin routes, CORS misconfig, path traversal, SSRF, and JWT/cookie tampering to raise privileges.

```python
# BAD: authenticated, but not authorized for this object
@router.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: int, db: DbSession, user: CurrentUser):
    return await db.get(Invoice, invoice_id)

# GOOD: the query itself is scoped to the caller; 404 (not 403) avoids id enumeration
@router.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: int, db: DbSession, user: CurrentUser) -> InvoiceOut:
    inv = await db.scalar(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.owner_id == user.id)
    )
    if inv is None:
        raise HTTPException(status_code=404)
    return InvoiceOut.model_validate(inv)
```

TS/React: never hide a button as the only control. The server must enforce the same rule. In Next.js, check authorization inside every Server Action and Route Handler, because middleware alone can be bypassed and Server Actions are public POST endpoints.

```ts
// app/actions.ts
"use server";
export async function deleteProject(id: string) {
  const session = await auth();                       // re-check inside the action
  if (!session) throw new Error("unauthenticated");
  const deleted = await prisma.project.deleteMany({   // scoped delete, not delete({ where: { id } })
    where: { id, ownerId: session.user.id },
  });
  if (deleted.count === 0) throw new Error("not found");
}
```

Checks:
- [ ] Authorization runs in a shared dependency or policy function, not copy-pasted per route.
- [ ] Use UUIDs / non-sequential ids as defense in depth, never as the control itself.
- [ ] SSRF guard on any server-side fetch of user URLs (see `ssrf.md`).
- [ ] Rate-limit or alert on repeated authz failures.

## A02:2025 Security Misconfiguration

```python
# BAD: production app with defaults
app = FastAPI(debug=True)  # tracebacks to clients

# GOOD: docs and debug off unless explicitly enabled per environment
app = FastAPI(
    debug=False,
    docs_url="/docs" if settings.expose_docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.expose_docs else None,
)
```

Checks:
- [ ] No default credentials. No sample/admin routes in prod. Directory listing off.
- [ ] Security headers set (CSP, HSTS, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `frame-ancestors`). See `web-security.md`.
- [ ] Containers run as non-root with a read-only root filesystem where possible. DB users have only the grants they need, so the app user cannot run DDL in prod.
- [ ] Cloud storage buckets are private by default. Signed URLs are short-lived.
- [ ] `uvicorn --proxy-headers` with `--forwarded-allow-ips` set to the real proxy only, so clients cannot spoof `X-Forwarded-For`.
- [ ] Next.js: only `NEXT_PUBLIC_*` vars reach the client, so no secret may carry that prefix.

## A03:2025 Software Supply Chain Failures

See `supply-chain.md`. Minimum checks: a committed lockfile, frozen installs in CI, an audit job, a release-age cooldown, actions pinned by SHA, trusted publishing for your own packages, and no `curl | sh` in Dockerfiles without checksum verification.

## A04:2025 Cryptographic Failures

```python
# BAD
import random, hashlib
token = str(random.random())                         # predictable
pw_hash = hashlib.sha256(password.encode()).hexdigest()  # fast hash, no salt
if token == provided: ...                            # timing leak

# GOOD
import secrets, hmac
from pwdlib import PasswordHash
token = secrets.token_urlsafe(32)
password_hash = PasswordHash.recommended()           # Argon2id
pw_hash = password_hash.hash(password)
if hmac.compare_digest(token, provided): ...
```

```ts
// TS: Web Crypto, never Math.random for security
const bytes = crypto.getRandomValues(new Uint8Array(32));
const id = crypto.randomUUID();
```

Checks:
- [ ] TLS for every hop, including the DB and internal services. Never set `verify=False` in httpx/requests.
- [ ] Symmetric encryption uses an AEAD (AES-GCM via `cryptography`'s `AESGCM`, or Fernet). Never ECB, never a reused nonce.
- [ ] Keys come from a KMS or secret manager and are rotatable (keep a key id alongside the ciphertext).
- [ ] Sensitive data is not cached client-side (`Cache-Control: no-store` on auth/PII responses).

## A05:2025 Injection

This covers SQL, NoSQL, OS command, LDAP, template (SSTI), header/CRLF, XSS, and prompt injection. See `input-validation-and-injection.md` and `llm-security.md`.

```python
# BAD: Jinja2 SSTI, the template itself comes from the user
Template(user_supplied).render()
# GOOD: user data only as context; autoescape on for HTML
env = Environment(autoescape=select_autoescape(["html", "xml"]))
env.get_template("email.html").render(name=user_name)
```

## A06:2025 Insecure Design

These are flaws no implementation can fix: missing rate limits on OTP, unlimited coupon reuse, password reset by security question, trusting client-computed prices.

```python
# BAD: price comes from the client
order_total = body.total
# GOOD: server recomputes from authoritative data
order_total = sum(item.qty * (await prices.get(item.sku)) for item in body.items)
```

Checks:
- [ ] Write a short threat model (assets, actors, trust boundaries, abuse cases) for each new feature that touches money, auth, or PII.
- [ ] Rate limits on login, signup, password reset, OTP, and expensive endpoints, applied per account as well as per IP.
- [ ] Idempotency keys on payment-like mutations.
- [ ] Abuse cases appear as tests ("user cannot redeem coupon twice").

## A07:2025 Authentication Failures

See `authn-authz.md`. Checks:
- [ ] Use an IdP or a vetted library rather than writing your own session/JWT framework.
- [ ] Argon2id for passwords, a breached-password check (k-anonymity HIBP API) on set/change, and a minimum of 8 characters with no composition rules (ASVS / NIST 800-63B).
- [ ] MFA available, and required for admin.
- [ ] Rotate the session id on login and privilege change. Logout invalidates the session server-side.
- [ ] Generic error messages ("invalid credentials"). Do the same Argon2 verify work for unknown users (a dummy hash) to prevent user enumeration by timing.

## A08:2025 Software or Data Integrity Failures

```python
# BAD: unauthenticated webhook
@router.post("/webhooks/stripe")
async def hook(request: Request):
    event = await request.json()

# GOOD: verify the HMAC over the raw body before parsing
@router.post("/webhooks/provider")
async def hook(request: Request, x_signature: Annotated[str, Header()]):
    raw = await request.body()
    expected = hmac.new(settings.webhook_secret.get_secret_value().encode(), raw, "sha256").hexdigest()
    if not hmac.compare_digest(expected, x_signature):
        raise HTTPException(status_code=401)
    event = WebhookEvent.model_validate_json(raw)
```

Checks:
- [ ] No `pickle`/`joblib`/`torch.load(weights_only=False)` on artifacts you did not produce. Prefer safetensors for model weights.
- [ ] CI artifacts and container images are signed or attested (Sigstore/cosign, GitHub artifact attestations).
- [ ] Auto-update and plugin mechanisms verify signatures.
- [ ] Subresource Integrity (`integrity=`) on any third-party `<script>` from a CDN.

## A09:2025 Security Logging and Alerting Failures

Checks (see `errors-and-observability` for the logging setup):
- [ ] Log authn success/failure, authz denial, input validation failures at a boundary, admin actions, and secret/key use. Each entry carries the user id, request id, source IP, and outcome.
- [ ] Never log passwords, tokens, session ids, API keys, or full PII. Use a redaction processor as a backstop.
- [ ] Logs are shipped off-host, append-only, and time-synced.
- [ ] At least one alert exists for brute force and one for a spike in authz denials.

## A10:2025 Mishandling of Exceptional Conditions

```python
# BAD: fail open
def is_allowed(user, resource) -> bool:
    try:
        return policy.check(user, resource)
    except Exception:
        return True          # outage of policy service grants access

# GOOD: fail closed, log, surface a generic error
def is_allowed(user, resource) -> bool:
    try:
        return policy.check(user, resource)
    except PolicyUnavailable:
        log.exception("policy check failed", extra={"user_id": user.id})
        return False
```

Checks:
- [ ] Global exception handler returns RFC 9457 `application/problem+json` with no stack traces or SQL.
- [ ] Never use a bare `except:` / `except Exception: pass`.
- [ ] Use transactions so a partial failure cannot leave half-applied state (money moved but not recorded).
- [ ] Resources are released on error (`async with`, `try/finally`), so exceptions cannot exhaust connection pools (DoS).
- [ ] Timeouts on every outbound call, plus limits on request size, JSON depth, upload size, and pagination.

## Sources

- https://top10.owasp.org/2025
- https://owasp.org/www-project-top-ten/
- https://cheatsheetseries.owasp.org/
- https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/
- https://nextjs.org/docs/app/guides/authentication
