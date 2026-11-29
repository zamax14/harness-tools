# Secrets management

A secret is anything that grants access: API keys, DB URLs with passwords, signing keys, OAuth client secrets, webhook secrets, cloud credentials, LLM provider keys, and session/cookie keys.

## Rules

1. **Never in source, never in git history, never in images.** A secret committed once is compromised, even if a later commit deletes it.
2. **Inject at runtime** through env vars or a secret manager (AWS Secrets Manager / GCP Secret Manager / Azure Key Vault / Vault / 1Password / Doppler / Infisical). Containers get secrets from the orchestrator, not from a `COPY .env`.
3. **Least privilege and per-environment.** Dev, staging, and prod each use different keys. Each service has its own credential with only the scopes it needs.
4. **Rotatable.** Every secret has an owner and a rotation procedure. Code supports two valid keys during rotation (key ids / `kid`).
5. **Never logged, never returned, never sent to the client bundle, never put in a prompt.**

## Local development: `.env` done right

```gitignore
# .gitignore
.env
.env.*
!.env.example
*.pem
*.key
```

```bash
# .env.example  (committed: names and safe placeholders only)
DATABASE_URL=postgresql+psycopg://app:CHANGE_ME@localhost:5432/app
OPENAI_API_KEY=
JWT_SIGNING_KEY=
```

## Typed settings with pydantic-settings and SecretStr

```python
from functools import lru_cache
from pydantic import PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: PostgresDsn
    jwt_signing_key: SecretStr
    openai_api_key: SecretStr
    environment: str = "dev"

@lru_cache
def get_settings() -> Settings:
    return Settings()   # fails fast at startup if a required secret is missing

s = get_settings()
print(s.openai_api_key)                    # SecretStr('**********')  safe in logs/reprs
client = OpenAI(api_key=s.openai_api_key.get_secret_value())  # unwrap only at the call site
```

Why `SecretStr`: `repr()`, `str()`, `model_dump()`, and tracebacks show `**********`, so the secret does not end up in logs, error trackers, or `print(settings)`. `model_dump_json()` also masks it. Unwrap with `.get_secret_value()` at the last moment.

Docker/Kubernetes secrets mounted as files: `SettingsConfigDict(secrets_dir="/run/secrets")` reads one file per field.

## TypeScript / Next.js / Vite

```ts
// env.ts: validate once at startup, server-only
import "server-only";                    // Next.js: build fails if imported from a client component
import { z } from "zod";

const Env = z.object({
  DATABASE_URL: z.url(),
  STRIPE_SECRET_KEY: z.string().startsWith("sk_"),
  NEXT_PUBLIC_API_BASE: z.url(),         // public by design
});
export const env = Env.parse(process.env);
```

- Next.js inlines only `NEXT_PUBLIC_*` into the client bundle. Vite exposes only `VITE_*` through `import.meta.env`. Astro exposes only `PUBLIC_*`. **Anything with those prefixes is public**, so never give a secret one.
- A browser app cannot keep a secret. Call third-party APIs that need a key from your server (route handler / server action / proxy).
- Never use `dotenv` in production containers. The platform injects env.

## Never log secrets

```python
# BAD
log.info("calling api", extra={"headers": dict(request.headers)})   # includes Authorization / Cookie
log.debug(f"settings={settings.model_dump()}")                     # ok only because SecretStr masks
httpx.get(url, params={"api_key": key})                              # keys in URLs land in proxy/access logs

# GOOD
log.info("calling api", extra={"endpoint": url, "status": r.status_code})
httpx.get(url, headers={"Authorization": f"Bearer {key}"})
```

Add a redaction processor as a backstop (structlog example, see `errors-and-observability`):

```python
SENSITIVE = {"password", "token", "authorization", "cookie", "api_key", "secret", "set-cookie"}

def redact(_, __, event: dict) -> dict:
    for k in list(event):
        if k.lower() in SENSITIVE:
            event[k] = "[REDACTED]"
    return event
```

Sentry/error trackers: keep `send_default_pii=False` and scrub request headers and bodies.

## Prevent commits: gitleaks in pre-commit and CI

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/gitleaks/gitleaks
    rev: v8.30.1          # pin; bump deliberately
    hooks:
      - id: gitleaks
```

```yaml
# .github/workflows/secrets.yml (job excerpt)
- uses: actions/checkout@<full-commit-sha>  # vX.Y.Z
  with: { fetch-depth: 0 }
- run: |
    docker run --rm -v "$PWD:/repo" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --redact  # `detect` is the deprecated alias
```

Also enable GitHub secret scanning and push protection on the repo (free for public repos), which blocks pushes that contain known provider key formats.

## When a secret leaks: incident procedure

1. **Revoke/rotate first.** Generate a new key at the provider and deploy it, then revoke the old one. Do this before cleaning git, because bots scrape GitHub for keys within minutes.
2. Check the provider's audit logs for use of the leaked key in the exposure window.
3. Remove it from history only after rotating (`git filter-repo --replace-text`), then force-push and ask collaborators to re-clone. Forks and caches may still have it, which is why rotation is the real fix.
4. Add a regression guard: a gitleaks rule or allowlist adjustment, and move the value into the secret manager.
5. Write down what leaked, when, and what was rotated.

## Rotation-friendly code

```python
# Accept current + previous signing keys during rotation; sign with current only.
KEYS = {"2026-11": settings.jwt_key_current, "2026-08": settings.jwt_key_previous}

def sign(payload: dict) -> str:
    return jwt.encode(payload, KEYS["2026-11"].get_secret_value(), algorithm="HS256",
                      headers={"kid": "2026-11"})

def verify(token: str) -> dict:
    kid = jwt.get_unverified_header(token).get("kid")
    key = KEYS.get(kid)
    if key is None:
        raise jwt.InvalidTokenError("unknown kid")
    return jwt.decode(token, key.get_secret_value(), algorithms=["HS256"], audience="app")
```

Reading `kid` from the unverified header is fine because it only selects among keys you hold. The algorithm stays pinned.

## Secrets in CI/CD

- Prefer OIDC federation (GitHub Actions `id-token: write` -> AWS/GCP/Azure role) over long-lived cloud keys stored as repo secrets.
- Use environment-scoped secrets (prod secrets available only to the `production` environment, with required reviewers).
- Never `echo` secrets. Never pass them as CLI args that appear in process lists or logs. Use env.
- `pull_request_target` and workflows on forks must not expose secrets to untrusted code. See `supply-chain.md`.

## Secrets and LLMs

- Never put API keys, DB credentials, or internal URLs in system prompts. Assume the system prompt leaks (LLM07:2025).
- Tools that need credentials hold them server-side. The model sees only the tool name and arguments.
- Redact secrets from documents before indexing them for RAG.

## Checklist

- [ ] `.env*` is gitignored. `.env.example` is committed with placeholders.
- [ ] Settings are typed. Secrets use `SecretStr`. The app fails fast on missing config.
- [ ] No secret has a public prefix (`NEXT_PUBLIC_`, `VITE_`, `PUBLIC_`).
- [ ] gitleaks runs in pre-commit and CI. Push protection is on.
- [ ] Separate credentials per environment and service, with least privilege.
- [ ] A rotation procedure is documented, and code accepts two keys during rotation.
- [ ] Logs, traces, and error reports are scrubbed (headers, query strings, bodies).

## Sources

- https://docs.pydantic.dev/latest/concepts/pydantic_settings/
- https://docs.pydantic.dev/latest/api/types/#pydantic.types.SecretStr
- https://nextjs.org/docs/app/guides/environment-variables
- https://vite.dev/guide/env-and-mode
- https://github.com/gitleaks/gitleaks
- https://docs.github.com/en/code-security/secret-scanning/introduction/about-push-protection
- https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/about-security-hardening-with-openid-connect
- https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html
