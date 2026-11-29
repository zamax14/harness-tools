# Project setup with uv (uv 0.13, Python 3.12+)

uv replaces pip, pip-tools, virtualenv, pyenv, pipx and poetry. One tool, one lockfile.

## Creating a project

```bash
uv init --package acme        # library or app you will import/install: src/acme/, build backend
uv init --app acme            # app that is never installed (scripts, notebooks); no build-system
uv init --lib acme            # library: src layout + py.typed marker
uv init --script tool.py      # single-file script with PEP 723 inline metadata
```

Default to `--package` for anything with tests: the src layout forces tests to import the
installed package, which catches missing files in the wheel and accidental imports of the cwd.

Resulting layout:

```text
acme/
  .python-version          # interpreter for local dev and CI (uv python pin 3.14)
  pyproject.toml
  uv.lock                  # commit it
  README.md
  src/acme/
    __init__.py
    py.typed               # add for libraries: tells type checkers you ship annotations
  tests/
    test_something.py      # no __init__.py needed with --import-mode=importlib
```

## Daily commands

| Task | Command | Notes |
|------|---------|-------|
| Add runtime dep | `uv add httpx` | writes `httpx>=0.29` and updates the lock |
| Add dev tool | `uv add --dev pytest` | goes to `[dependency-groups].dev` |
| Add to named group | `uv add --group lint ruff==0.17.6` | |
| Add optional extra | `uv add --optional cli typer` | for library users: `pip install acme[cli]` |
| Remove | `uv remove httpx` | |
| Run anything in env | `uv run pytest`, `uv run python -m acme` | syncs first; no `source .venv/bin/activate` |
| Sync env to lock | `uv sync` | `--locked` in CI: error if lock is out of date |
| Upgrade one package | `uv lock --upgrade-package httpx` | |
| Upgrade everything | `uv lock --upgrade` | review the diff of `uv.lock` |
| Show tree | `uv tree --outdated` | |
| One-off tool | `uvx ruff check` / `uvx --from httpie http` | ephemeral, not in the project |
| Global CLI tool | `uv tool install ruff` | |
| Install Python | `uv python install 3.14` | `uv python pin 3.14` writes `.python-version` |
| Bump version | `uv version --bump minor` | also `patch`, `major`, `alpha`, `rc`... |
| Export for pip/Docker | `uv export --no-dev --no-emit-project -o requirements.txt` | prefer `uv sync` in Docker |

Experimental in 0.13 (print a warning, may change): `uv check` (type check via ty), `uv format`
(runs its own pinned ruff), `uv audit` (vulnerability scan). Use them locally if you like; in CI
call the pinned tools from the dev group so versions are reproducible.

## pyproject.toml essentials

See `${CLAUDE_SKILL_DIR}/examples/pyproject.toml` for the full template. Key decisions:

- `requires-python`: libraries declare the oldest version CI tests (`>=3.12`); applications
  can declare exactly what they deploy (`>=3.14`). uv resolves for every version in the range,
  so a too-wide range can force old dependency versions.
- `dependencies`: lower bounds only (`>=`). Upper bounds (`<2`) on libraries cause unsolvable
  resolutions for your users; the lockfile already pins applications.
- `license = "MIT"`: SPDX string (PEP 639). Do not also add `License ::` classifiers.
- `[project.scripts]`: console entry points. `acme = "acme.cli:main"` -> `uv run acme`.
- `[build-system]`: `uv_build` for pure-Python src layouts. Use hatchling for build hooks or
  `hatch-vcs` git-tag versions; maturin/scikit-build-core for Rust/C extensions.

### Dependency groups vs extras

```toml
# BAD: dev tooling as an extra - it is published in the wheel metadata and users can install it.
[project.optional-dependencies]
dev = ["pytest", "ruff"]

# GOOD: PEP 735 groups are local-only and never published.
[dependency-groups]
dev = [{ include-group = "lint" }, { include-group = "test" }]
lint = ["ruff==0.17.6", "pyright==1.1.414"]
test = ["pytest>=9.0", "pytest-cov>=7.0"]
docs = ["mkdocs-material>=9"]

[tool.uv]
default-groups = ["dev"]          # what `uv sync` installs without flags
```

`uv sync --no-dev` for production images, `uv sync --only-group lint` for a fast lint job,
`uv sync --all-groups` to get everything.

### Supply-chain guards

```toml
[tool.uv]
exclude-newer = "7 days"          # ignore releases newer than a week (cooldown for compromised uploads)
```

Also: commit `uv.lock` (contains hashes), use `uv sync --locked` in CI, and prefer trusted
publishing (OIDC) over API tokens when publishing.

## Lockfile rules

- `uv.lock` is cross-platform and universal; commit it for apps and libraries alike.
- Never edit it by hand. Merge conflict: take either side, then run `uv lock`.
- CI must fail on drift: `uv sync --locked` (or `uv lock --check`).
- `--frozen` uses the lock without checking it against pyproject; use only when you just
  generated it (Docker layer caching), never as a way to silence `--locked` errors.

## Single-file scripts (PEP 723)

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.28", "rich"]
# ///
import httpx
from rich import print

print(httpx.get("https://example.org").status_code)
```

```bash
uv add --script fetch.py polars     # edits the inline block
uv run fetch.py                     # isolated cached env, no project needed
uv lock --script fetch.py           # optional: fetch.py.lock for reproducibility
```

Shebang for executable scripts: `#!/usr/bin/env -S uv run --script`.

Use scripts for one-file automation. As soon as you need a second module or tests, convert to a
package with `uv init --package`.

## Workspaces (monorepo)

```toml
# root pyproject.toml
[tool.uv.workspace]
members = ["packages/*"]

[tool.uv.sources]
acme-core = { workspace = true }
```

One lockfile for all members; `uv run --package acme-api pytest`. Use a workspace only when
packages are released or deployed separately; otherwise keep one package with subpackages.

## Other sources

```toml
[tool.uv.sources]
torch = { index = "pytorch-cu128" }
mylib = { git = "https://github.com/me/mylib", tag = "v1.2.0" }
localpkg = { path = "../localpkg", editable = true }

[[tool.uv.index]]
name = "pytorch-cu128"
url = "https://download.pytorch.org/whl/cu128"
explicit = true                    # only packages that name this index use it
```

## Packaging and publishing

```bash
uv build                           # sdist + wheel into dist/
uvx twine check dist/*             # optional metadata sanity check
uv publish                         # trusted publishing from GitHub Actions, or UV_PUBLISH_TOKEN
```

Checklist before the first release:

- [ ] `src/<pkg>/py.typed` exists if the package is typed.
- [ ] Version lives in exactly one place (`[project].version`, bumped with `uv version --bump`).
      Read it at runtime with `importlib.metadata.version("acme")`, not a duplicated `__version__`.
- [ ] `readme`, `license`, `requires-python`, `[project.urls]` set.
- [ ] Build in CI and install the wheel in a clean env (`uv run --isolated --with dist/*.whl python -c "import acme"`).
- [ ] Tag the release; publish from CI, not a laptop.

## Pitfalls

- `uv pip install x` inside a project: changes the venv but not pyproject or lock; the next
  `uv sync` removes it. Use `uv add`.
- Activating a venv and running `python` from another project: use `uv run` so the right env is used.
- Adding `__init__.py` to `tests/` with the src layout and `rootdir` imports: makes pytest import
  `tests` as a package and can shadow names. Use `--import-mode=importlib` and no `__init__.py`.
- Flat layout (`acme/` next to `pyproject.toml`): tests pass because cwd is on `sys.path` even if
  the wheel is missing modules. Use src layout.
- Pinning `==` in a library's `dependencies`: forces conflicts on downstream users.
- Forgetting `.python-version` in CI: uv may pick a different interpreter than you develop on.

Sources:
- https://docs.astral.sh/uv/concepts/projects/init/
- https://docs.astral.sh/uv/concepts/projects/dependencies/
- https://docs.astral.sh/uv/concepts/projects/sync/
- https://docs.astral.sh/uv/guides/scripts/
- https://docs.astral.sh/uv/concepts/build-backend/
- https://docs.astral.sh/uv/reference/settings/
- https://peps.python.org/pep-0735/
- https://peps.python.org/pep-0723/
- https://peps.python.org/pep-0639/
