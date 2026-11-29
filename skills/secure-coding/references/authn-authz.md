# Authentication and authorization

Authentication (authN) answers who you are. Authorization (authZ) answers what you may do with this specific object. Most real breaches are authZ bugs on an authenticated route.

## 1. Choose the mechanism

| Situation | Use |
|---|---|
| First-party web app (React/Next/Astro + own API) | Server-side session in an HttpOnly cookie, or a Backend-for-Frontend that holds OAuth tokens server-side |
| "Login with Google/GitHub/Entra" / SSO | OIDC Authorization Code flow + PKCE, via Authlib (Python) or Auth.js / an IdP SDK (TS) |
| Public API for third-party clients | OAuth2 access tokens (opaque or JWT) issued by an authorization server |
| Machine-to-machine | OAuth2 client credentials, mTLS, or workload identity (cloud IAM / GitHub OIDC) |
| CLI / device | OAuth2 Device Authorization Grant |

Never use the implicit flow or the Resource Owner Password Credentials grant. Both are removed in OAuth 2.1 / RFC 9700 (OAuth 2.0 Security BCP). Use PKCE for all clients, confidential ones included.

## 2. Password storage (Argon2id via pwdlib)

This matches FastAPI's current docs. pwdlib replaced passlib, which is unmaintained.

```bash
uv add "pwdlib[argon2]"
```

```python
from pwdlib import PasswordHash

password_hash = PasswordHash.recommended()     # Argon2id with sane params
DUMMY_HASH = password_hash.hash("dummy-password-for-timing")

def hash_password(pw: str) -> str:
    return password_hash.hash(pw)

def authenticate(db, username: str, pw: str) -> User | None:
    user = db.get_user(username)
    if user is None:
        password_hash.verify(pw, DUMMY_HASH)   # equalize timing, blocks user enumeration
        return None
    ok, new_hash = password_hash.verify_and_update(pw, user.password_hash)
    if not ok:
        return None
    if new_hash:                                # params or algorithm upgraded -> rehash
        db.update_password_hash(user.id, new_hash)
    return user
```

To migrate from bcrypt, use `PasswordHash([Argon2Hasher(), BcryptHasher()])` (imports from `pwdlib.hashers.argon2` / `pwdlib.hashers.bcrypt`, extras `pwdlib[argon2,bcrypt]`). The first hasher is current, so `verify_and_update` rehashes bcrypt hashes to Argon2 on the next login.

Policy (NIST SP 800-63B / ASVS V6):
- Minimum length 8 (15 if passwords are the only factor). Allow at least 64 characters and all Unicode/spaces. No composition rules and no forced periodic rotation.
- Check new passwords against breached lists (the HIBP range API uses k-anonymity, so only a SHA-1 prefix leaves your server).
- Throttle by account and by IP. Use progressive delays rather than a hard lockout that enables DoS.
- Offer MFA (TOTP or WebAuthn/passkeys) and require it for admins. Passkeys are phishing-resistant and the best default for new consumer apps.

## 3. JWT: pitfalls and safe verification

| Pitfall | Effect | Fix |
|---|---|---|
| Reading `alg` from the header | `alg: none` accepted, or RS256->HS256 key confusion (public key used as the HMAC secret) | Pass a fixed `algorithms=[...]` list; never mix HS and RS in one list |
| Not checking `aud` | A token minted for service A works on service B | `audience="api://orders"` |
| Not checking `iss` | Tokens from another tenant/IdP accepted | `issuer="https://idp.example.com/"` |
| Missing `exp` accepted | Eternal tokens | `options={"require": ["exp", ...]}` |
| Long-lived access tokens | Stolen token works for days | 5-15 min access tokens + rotating refresh tokens |
| Secret `"secret"` / short HS key | Offline brute force | HS256 key >= 32 random bytes (`secrets.token_bytes(32)`) |
| Sensitive data in payload | JWT is base64, not encrypted | Put only ids/scopes in it |
| Trusting `jku`/`x5u`/`kid` to fetch arbitrary keys | Attacker supplies their own key | Fetch keys only from your configured JWKS URL |
| No revocation story | Cannot log out a stolen token | Short TTL + refresh-token rotation with reuse detection, or a `jti` denylist |

```bash
uv add pyjwt[crypto]
```

```python
import jwt
from jwt import PyJWKClient

JWKS = PyJWKClient("https://idp.example.com/.well-known/jwks.json")  # caches keys, refreshes on unknown kid

def verify_access_token(token: str) -> dict:
    signing_key = JWKS.get_signing_key_from_jwt(token)
    return jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],                     # pinned, never from the header
        audience="api://orders",
        issuer="https://idp.example.com/",
        options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        leeway=30,                                # seconds of clock skew
    )
```

```python
# BAD: every one of these is a real-world bug
jwt.decode(token, options={"verify_signature": False})       # trusts anything
jwt.decode(token, key, algorithms=jwt.algorithms.get_default_algorithms())
jwt.decode(token, public_key_pem, algorithms=["RS256", "HS256"])  # key confusion
```

TS: use `jose` (`jwtVerify(token, createRemoteJWKSet(url), { issuer, audience, algorithms: ["RS256"] })`), and never `jsonwebtoken.decode()` for trust decisions.

## 4. FastAPI: current user dependency

```python
from typing import Annotated
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")

CREDENTIALS_EXC = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)

async def get_current_user(token: Annotated[str, Depends(oauth2_scheme)], db: DbSession) -> User:
    try:
        claims = verify_access_token(token)
    except jwt.PyJWTError:
        raise CREDENTIALS_EXC from None          # fail closed, no detail leak
    user = await db.get(User, int(claims["sub"]))
    if user is None or not user.is_active:
        raise CREDENTIALS_EXC
    return user

CurrentUser = Annotated[User, Depends(get_current_user)]
```

## 5. Authorization: object-level, centrally enforced

Scope queries to the caller inside a dependency, so a route cannot forget the check.

```python
from fastapi import Path

async def get_owned_project(
    project_id: Annotated[int, Path()], user: CurrentUser, db: DbSession
) -> Project:
    project = await db.scalar(
        select(Project).where(Project.id == project_id, Project.org_id == user.org_id)
    )
    if project is None:
        raise HTTPException(status_code=404)    # do not reveal existence
    return project

OwnedProject = Annotated[Project, Depends(get_owned_project)]

def require_role(*roles: str):
    async def checker(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403)
        return user
    return Depends(checker)

@router.delete("/projects/{project_id}", dependencies=[require_role("admin", "owner")])
async def delete_project(project: OwnedProject, db: DbSession) -> None:
    await db.delete(project)
```

Rules:
- Deny by default: a router-level `dependencies=[Depends(get_current_user)]` makes new routes protected automatically. Opt public routes out explicitly.
- Check permissions on writes and nested resources too (`/projects/{p}/tasks/{t}`). Confirm `t` belongs to `p` and `p` belongs to the user.
- Do not trust role/tenant claims sent in the request body. Read them from the server-side session or the verified token.
- Multi-tenant DBs: add a tenant filter at the session/query layer (SQLAlchemy `with_loader_criteria`, Postgres Row-Level Security) as defense in depth.
- For complex policies (ReBAC/ABAC), use one policy module (or OpenFGA/Cerbos/Oso) rather than ad-hoc `if`s.
- Next.js: verify the session inside every Server Action, Route Handler, and data-access function. A middleware-only check is not authorization.

## 6. Sessions and cookies

```python
response.set_cookie(
    "session", session_id,
    httponly=True,        # JS cannot read it -> XSS cannot steal it
    secure=True,          # HTTPS only
    samesite="lax",       # blocks most cross-site POST CSRF; "strict" for admin apps
    max_age=60 * 60 * 8,
    path="/",
)
```

- Use the `__Host-` prefix (`__Host-session`) to force `Secure`, `Path=/`, and no `Domain`, which blocks subdomain cookie injection.
- Session ids come from `secrets.token_urlsafe(32)`, are stored server-side (Redis/DB), and are rotated on login and privilege change. Logout deletes them server-side.
- Use both an idle timeout and an absolute lifetime.
- Cookie auth needs CSRF protection on unsafe methods. See `web-security.md`.

## 7. OIDC client checklist

- [ ] Authorization Code + PKCE (`S256`). `state` checked (CSRF). `nonce` checked in the ID token.
- [ ] Redirect URIs are registered as exact strings, with no wildcards.
- [ ] Validate the ID token: `iss`, `aud` == client_id, `exp`, signature from the discovery JWKS.
- [ ] Use the ID token for login only. Call APIs with the access token.
- [ ] Do not accept unverified emails from the IdP to link accounts (`email_verified` must be true, and the provider must be trusted for that domain).
- [ ] Tokens stay server-side (BFF), or in memory with refresh via an HttpOnly cookie. Never in `localStorage`.

## 8. Tests that must exist

```python
def test_cannot_read_other_users_invoice(client, alice_token, bob_invoice):
    r = client.get(f"/invoices/{bob_invoice.id}", headers={"Authorization": f"Bearer {alice_token}"})
    assert r.status_code == 404

def test_rejects_alg_none(client):
    header_payload = "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxIn0."
    r = client.get("/me", headers={"Authorization": f"Bearer {header_payload}"})
    assert r.status_code == 401

def test_rejects_expired_token(client, make_token):
    r = client.get("/me", headers={"Authorization": f"Bearer {make_token(exp_delta=-60)}"})
    assert r.status_code == 401
```

## Sources

- https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/
- https://frankie567.github.io/pwdlib/
- https://pyjwt.readthedocs.io/en/stable/usage.html
- https://github.com/panva/jose
- https://datatracker.ietf.org/doc/html/rfc9700
- https://datatracker.ietf.org/doc/html/rfc8725
- https://pages.nist.gov/800-63-4/sp800-63b.html
- https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html
- https://docs.authlib.org/
