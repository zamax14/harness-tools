# Authentication and authorization

Default for first-party APIs: OAuth2 password flow issuing short-lived JWT access tokens,
passwords hashed with argon2 via `pwdlib`, tokens signed and verified with PyJWT. For third-party
or enterprise login, delegate to an OIDC provider and only verify its tokens.

Libraries (Nov 2026): `pyjwt>=2.15`, `pwdlib[argon2]>=0.4`. Do not use `passlib` (unmaintained,
breaks on new bcrypt) or `python-jose` (unmaintained). The FastAPI tutorial itself uses
PyJWT + pwdlib.

## Password hashing

```python
from pwdlib import PasswordHash

password_hash = PasswordHash.recommended()       # argon2id with current recommended params
DUMMY_HASH = password_hash.hash("dummy-password") # for timing-safe "user not found"


def hash_password(plain: str) -> str:
    return password_hash.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return password_hash.verify(plain, hashed)
```

- `verify_and_update(plain, hashed)` returns `(valid, new_hash | None)`; store `new_hash` when
  parameters were upgraded.
- Hashing costs ~50 ms CPU. In `async def` routes call it via
  `await anyio.to_thread.run_sync(verify_password, plain, hashed)`, or declare the login route `def`.
- Enforce length bounds in the schema (`min_length=12`, `max_length=128`) to block
  multi-megabyte passwords that burn CPU.

## Tokens

```python
from datetime import UTC, datetime, timedelta

import jwt
from jwt.exceptions import InvalidTokenError

ALGORITHM = "HS256"


def create_access_token(sub: str, *, secret: str, minutes: int, scopes: list[str]) -> str:
    now = datetime.now(UTC)
    claims = {"sub": sub, "iat": now, "exp": now + timedelta(minutes=minutes), "scope": " ".join(scopes)}
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def decode_access_token(token: str, *, secret: str) -> dict[str, object]:
    # algorithms is mandatory: never let the token header choose (alg=none / key-confusion attacks)
    return jwt.decode(token, secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})
```

- `sub` is a string id (user id, not email; emails change). PyJWT validates `exp`, `nbf`, `iat`
  automatically; add `audience=` / `issuer=` when you set `aud` / `iss`.
- Secret: 32+ random bytes (`openssl rand -hex 32`) from settings as `SecretStr`.
- Use RS256/ES256 (asymmetric) when other services must verify tokens without the signing key;
  publish the public key (JWKS). Verify external IdP tokens with `jwt.PyJWKClient(jwks_url)`.
- Access tokens: 5-30 min. Refresh tokens: opaque random strings stored hashed in the DB, rotated
  on use, revocable. Do not make refresh tokens long-lived JWTs you cannot revoke.
- Never put secrets or PII in claims; JWTs are signed, not encrypted.

## Security dependencies

```python
from typing import Annotated

from fastapi import Depends, Security
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm, SecurityScopes

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/auth/token",
    scopes={"items:read": "Read items", "items:write": "Create and edit items"},
)


class AuthError(AppError):
    status_code = 401
    title = "Not authenticated"


async def get_current_user(
    security_scopes: SecurityScopes,
    token: Annotated[str, Depends(oauth2_scheme)],
    session: SessionDep,
    settings: SettingsDep,
) -> User:
    try:
        claims = decode_access_token(token, secret=settings.jwt_secret.get_secret_value())
    except InvalidTokenError as exc:
        raise AuthError("Invalid or expired token") from exc
    granted = set(str(claims.get("scope", "")).split())
    if missing := set(security_scopes.scopes) - granted:
        raise ForbiddenError(f"Missing scopes: {' '.join(sorted(missing))}")
    user = await session.get(User, int(str(claims["sub"])))
    if user is None or not user.is_active:
        raise AuthError("Invalid or expired token")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
ItemsWriter = Annotated[User, Security(get_current_user, scopes=["items:write"])]
```

The `AuthError` handler must add `WWW-Authenticate: Bearer` (RFC 6750). With the problem-details
handler from `errors.md`, pass headers through:

```python
async def auth_error(request: Request, exc: AuthError) -> JSONResponse:
    return problem(request, 401, exc.title, exc.detail, headers={"WWW-Authenticate": "Bearer"})
```

## Login endpoint

```python
class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/auth/token")
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: SessionDep,
    settings: SettingsDep,
) -> Token:
    user = await session.scalar(select(User).where(User.email == form.username.lower()))
    if user is None:
        # same work as a real check: response time does not reveal whether the account exists
        await anyio.to_thread.run_sync(verify_password, form.password, DUMMY_HASH)
        raise AuthError("Incorrect username or password")
    if not await anyio.to_thread.run_sync(verify_password, form.password, user.hashed_password):
        raise AuthError("Incorrect username or password")
    scopes = [s for s in form.scopes if s in user.allowed_scopes]
    return Token(access_token=create_access_token(
        str(user.id), secret=settings.jwt_secret.get_secret_value(),
        minutes=settings.access_token_minutes, scopes=scopes))
```

- Same error message for unknown user and wrong password (no account enumeration).
- `OAuth2PasswordRequestForm` reads form data (needs `python-multipart`, included in
  `fastapi[standard]`). The field is called `username` even if it holds an email.
- Rate-limit login (per IP and per account) at the proxy or with a limiter; lock out or add
  delay after repeated failures.

## Authorization patterns

| Need | Pattern |
|---|---|
| Any logged-in user | `user: CurrentUser` |
| OAuth2 scopes (shown in Swagger "Authorize") | `Security(get_current_user, scopes=[...])` |
| Role check | callable class dependency `RequireRole("admin")` |
| Ownership (row belongs to user) | check in the service, filter queries by `owner_id` |
| Whole router protected | `APIRouter(dependencies=[Depends(get_current_user)])` |

Filter by ownership in the query, not after loading:

```python
# BAD: loads any item, then checks; easy to forget the check on a new endpoint
item = await session.get(Item, item_id)
# GOOD: the query itself is scoped
item = await session.scalar(select(Item).where(Item.id == item_id, Item.owner_id == user.id))
if item is None:
    raise NotFoundError(f"Item {item_id} not found")   # 404 also hides existence
```

## Other schemes

- Service-to-service API keys: `APIKeyHeader(name="X-API-Key")`; store keys hashed (sha256 is
  fine for high-entropy random keys), compare with `hmac.compare_digest`.
- Browser SPA on the same site: prefer an HttpOnly, Secure, SameSite=Lax cookie session over
  tokens in `localStorage` (XSS can read localStorage). Cookie auth needs CSRF protection for
  unsafe methods; `strict_content_type` (default on) blocks the no-preflight JSON variant only.
- `HTTPBearer()` when you do not want the OAuth2 password flow in OpenAPI but still accept
  `Authorization: Bearer`.

## Pitfalls

- `jwt.decode(token, key)` without `algorithms` raises in PyJWT 2; never "fix" it with
  `options={"verify_signature": False}`.
- Comparing secrets with `==`: timing leak. Use `hmac.compare_digest`.
- Logging the `Authorization` header or the login form body.
- Long-lived access tokens as a substitute for refresh logic.
- Checking `user.is_active` only at login: check it in `get_current_user` so deactivation is
  effective before token expiry.

## Checklist

- [ ] pwdlib argon2 (`PasswordHash.recommended()`), no passlib/python-jose.
- [ ] `jwt.decode(..., algorithms=[...])`, `exp` required, secret from `SecretStr` settings.
- [ ] Unknown user path verifies against a dummy hash; identical error message.
- [ ] 401 responses include `WWW-Authenticate: Bearer`.
- [ ] Ownership enforced in queries; 404 for others' resources.
- [ ] Hashing off the event loop in async routes.

Sources:
- https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/
- https://fastapi.tiangolo.com/advanced/security/oauth2-scopes/
- https://pyjwt.readthedocs.io/en/stable/usage.html
- https://frankie567.github.io/pwdlib/
- https://www.rfc-editor.org/rfc/rfc6750.html
- https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html
- https://fastapi.tiangolo.com/advanced/strict-content-type/
