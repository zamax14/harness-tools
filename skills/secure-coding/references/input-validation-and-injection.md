# Input validation and injection

Rule of thumb: **validate on input, encode on output, parameterize at the sink.** Validation narrows what reaches the code. It does not replace parameterized queries or output escaping, because a valid string can still be a payload.

## 1. Validate at trust boundaries with a schema

### Python: pydantic v2

```python
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, StringConstraints

Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=32,
                                            pattern=r"^[a-z0-9_]+$")]

class CreateUser(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=10_000)  # reject unknown fields
    username: Username
    email: EmailStr                       # requires `pydantic[email]`
    age: Annotated[int, Field(ge=13, le=150)]
    role: Literal["viewer", "editor"] = "viewer"   # never accept "admin" from the client
    avatar_url: HttpUrl | None = None
```

Why `extra="forbid"`: without it, unknown fields are silently dropped. That is safe for pydantic itself, but code that later does `User(**request_dict)` or `.model_dump()` into an ORM can mass-assign `is_admin`. Use separate input and output models (`UserCreate`, `UserOut`), and never reuse the ORM model as the request body.

```python
# BAD: mass assignment
user = User(**(await request.json()))
# GOOD: explicit whitelist via schema
data = CreateUser.model_validate_json(await request.body())
user = User(username=data.username, email=data.email, age=data.age, role=data.role)
```

Other boundaries need the same treatment: queue messages, CLI args, env (`pydantic-settings`), files you parse, webhook bodies, LLM tool-call arguments, and rows from third-party APIs.

```python
from pydantic import TypeAdapter
events = TypeAdapter(list[WebhookEvent]).validate_json(raw_bytes)
```

### TypeScript: zod v4

```ts
import { z } from "zod";

export const CreateUser = z.strictObject({            // unknown keys -> error
  username: z.string().trim().min(3).max(32).regex(/^[a-z0-9_]+$/),
  email: z.email(),                                    // v4 top-level format
  age: z.number().int().min(13).max(150),
  role: z.enum(["viewer", "editor"]).default("viewer"),
  avatarUrl: z.url({ protocol: /^https$/ }).optional(),
});
export type CreateUser = z.infer<typeof CreateUser>;

// Route handler / server action
const parsed = CreateUser.safeParse(await req.json());
if (!parsed.success) {
  return Response.json({ title: "Invalid input", errors: z.treeifyError(parsed.error) }, { status: 422 });
}
```

Client-side validation is UX only, so re-validate on the server with the same schema (share it from a common module).

Checks:
- [ ] Every string has a max length. Every number has a range. Every list has a max size.
- [ ] Enumerations use `Literal`/`z.enum`, not free strings.
- [ ] Request body size is capped at the proxy (nginx `client_max_body_size`) or app level.
- [ ] Prefer allowlists (regex for allowed chars) over denylists (stripping `<script>`).

## 2. SQL injection

### SQLAlchemy 2.0

```python
from sqlalchemy import select, text

# BAD: f-string into SQL
await session.execute(text(f"SELECT * FROM users WHERE email = '{email}'"))

# GOOD: Core/ORM select() binds parameters automatically
user = await session.scalar(select(User).where(User.email == email))

# GOOD: text() with named bind params
rows = await session.execute(text("SELECT id FROM users WHERE email = :email"), {"email": email})
```

Identifiers (column names, sort order, table names) cannot be bound, so map them through an allowlist:

```python
SORTABLE = {"created": User.created_at, "name": User.username}

def list_users(sort: str = "created", desc: bool = False):
    col = SORTABLE.get(sort)
    if col is None:
        raise ValueError("invalid sort")
    return select(User).order_by(col.desc() if desc else col.asc())
```

`LIKE` patterns: bind the value and escape the wildcards if users should not use them. Use `User.username.contains(term, autoescape=True)`.

### pandas / DuckDB / polars

```python
# BAD
duckdb.sql(f"SELECT * FROM t WHERE city = '{city}'")
# GOOD
duckdb.execute("SELECT * FROM t WHERE city = ?", [city]).df()
pd.read_sql(text("SELECT * FROM t WHERE city = :c"), conn, params={"c": city})
```

### Prisma

```ts
// BAD: Unsafe variant with interpolation
await prisma.$queryRawUnsafe(`SELECT * FROM "User" WHERE email = '${email}'`);
// GOOD: tagged template binds parameters
await prisma.$queryRaw`SELECT * FROM "User" WHERE email = ${email}`;
// Dynamic identifiers: allowlist then Prisma.raw on the constant only
```

## 3. OS command injection

```python
import subprocess

# BAD: shell parses user input
subprocess.run(f"convert {filename} out.png", shell=True)
os.system("ping " + host)

# GOOD: argv list, no shell, `--` ends option parsing, timeout, check
subprocess.run(["convert", "--", filename, "out.png"], check=True, timeout=30,
               capture_output=True)
```

- Even without a shell, an argument starting with `-` can be parsed as an option (argument injection, for example `git` `--upload-pack=`). Use `--` and/or validate with a regex.
- Prefer a library over a subprocess (Pillow over `convert`, `shutil` over `cp`).
- Node: use `execFile`/`spawn` with an args array, and never `exec(string)`.

```ts
import { execFile } from "node:child_process";
execFile("git", ["log", "--format=%H", "--", path], { timeout: 10_000 }, cb);
```

## 4. Path traversal

```python
from pathlib import Path

BASE = Path("/srv/uploads").resolve()

# BAD: "../../etc/passwd" or an absolute path escapes BASE
def read_bad(name: str) -> bytes:
    return (BASE / name).read_bytes()

# GOOD: resolve (follows symlinks) and confirm containment
def safe_path(name: str) -> Path:
    p = (BASE / name).resolve()
    if not p.is_relative_to(BASE):
        raise PermissionError("path escapes base dir")
    return p
```

- `Path.is_relative_to` exists since Python 3.9. `os.path.commonpath([BASE, p]) == str(BASE)` is the older equivalent. Never use `str.startswith`, because `/srv/uploads2` passes.
- For uploads, ignore the client filename. Store as `f"{uuid4()}{allowed_ext}"` and keep the original name only as metadata.
- Archive extraction (zip slip): on Python 3.12+, use `tarfile.extractall(path, filter="data")` (the default from 3.14). For zip, check every member with `safe_path`.
- Node: `path.resolve(base, name)` then `rel = path.relative(base, p)`. Reject if `rel.startsWith("..") || path.isAbsolute(rel)`.

## 5. File uploads

```python
from fastapi import UploadFile, HTTPException

ALLOWED = {"image/png": ".png", "image/jpeg": ".jpg"}
MAX = 5 * 1024 * 1024

async def save_upload(f: UploadFile) -> Path:
    data = await f.read(MAX + 1)
    if len(data) > MAX:
        raise HTTPException(413)
    kind = sniff_mime(data)              # e.g. check magic bytes; never trust f.content_type
    if kind not in ALLOWED:
        raise HTTPException(415)
    dest = BASE / f"{uuid4()}{ALLOWED[kind]}"
    dest.write_bytes(data)
    return dest
```

- Serve uploads from a separate domain or with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`, so an uploaded HTML/SVG cannot run as your origin.
- SVG is active content (scripts). Sanitize it or reject it.
- Re-encode images (Pillow `Image.open(...).save(...)`) to strip polyglots and metadata. Set `Image.MAX_IMAGE_PIXELS` against decompression bombs.

## 6. Unsafe deserialization

| Format | Unsafe | Safe |
|---|---|---|
| Python objects | `pickle.loads`, `joblib.load`, `dill`, `shelve` on untrusted data | JSON + pydantic, msgpack |
| YAML | `yaml.load(s)`, `yaml.load(s, Loader=yaml.Loader)` / `UnsafeLoader` | `yaml.safe_load(s)` |
| PyTorch | `torch.load(f)` with `weights_only=False` | `torch.load(f, weights_only=True)` (default since torch 2.6), or `safetensors` |
| NumPy | `np.load(f, allow_pickle=True)` | `np.load(f)` (default `allow_pickle=False`) |
| pandas | `pd.read_pickle` on untrusted files | parquet / CSV |
| JS | `eval`, `new Function`, `node-serialize` | `JSON.parse` + zod |
| XML | `xml.etree` on untrusted input (entity expansion) | `defusedxml` |

Hugging Face models: prefer repos with `.safetensors`, and never set `trust_remote_code=True` for an unreviewed repo.

## 7. Other injection sinks

- **Header/CRLF:** never put raw user input in response headers or `Location`. Validate redirect targets against an allowlist of paths (`/` + safe chars) to prevent open redirects.
- **Log injection:** structured JSON logs neutralize forged `\n` lines. Do not concatenate input into log message templates.
- **Regex DoS (ReDoS):** never compile user-supplied regexes. Avoid nested quantifiers (`(a+)+`) on untrusted input and cap input length first. Python 3.11+ supports atomic groups and possessive quantifiers.
- **NoSQL:** reject operator objects (`{"$gt": ""}`) by validating types with the schema.
- **CSV/formula injection:** when exporting user data to CSV for spreadsheets, prefix cells starting with `= + - @ \t \r` with `'`.
- **Template injection:** see `owasp-top10-2025.md` A05.

## Regression tests

```python
import pytest

@pytest.mark.parametrize("name", ["../../etc/passwd", "/etc/passwd", "a/../../x", "..\\..\\win.ini"])
def test_safe_path_rejects_traversal(name):
    with pytest.raises(PermissionError):
        safe_path(name)

def test_sort_rejects_injection():
    with pytest.raises(ValueError):
        list_users(sort="created; DROP TABLE users")
```

Property-based fuzzing of validators with Hypothesis or fast-check is covered in the `testing` skill.

## Sources

- https://docs.pydantic.dev/latest/concepts/config/
- https://docs.pydantic.dev/latest/concepts/types/
- https://zod.dev/v4
- https://zod.dev/api
- https://docs.sqlalchemy.org/en/20/core/sqlelement.html#sqlalchemy.sql.expression.text
- https://www.prisma.io/docs/orm/prisma-client/using-raw-sql/raw-queries
- https://docs.python.org/3/library/subprocess.html#security-considerations
- https://docs.python.org/3/library/tarfile.html#extraction-filters
- https://pytorch.org/docs/stable/generated/torch.load.html
- https://cheatsheetseries.owasp.org/cheatsheets/Input_Validation_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html
- https://cheatsheetseries.owasp.org/cheatsheets/Deserialization_Cheat_Sheet.html
