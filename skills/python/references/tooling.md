# Tooling: ruff, pyright/mypy, pytest, CI

All tools run through `uv run` from the pinned dev group. Versions verified late 2026:
ruff 0.17, pyright 1.1.41x, mypy 2.x, pytest 9.2, pytest-cov 7, ty 0.0.x (beta).

## Ruff (lint + format + import sorting)

Ruff 0.16 (July 2026) changed the default rule set from 59 rules to ~413 curated rules covering
bugbear (B), pyupgrade (UP), simplify (SIM), Ruff (RUF), pylint (PL*), flake8-async (ASYNC),
isort (I001), naming (N999), pyi, refurb and more. It also dropped 18 style-only E/F rules
(E402, E701/E702, E711/E712, E731, E741, F403/F405...).

Consequences:

- Keep the defaults and use `extend-select` for extra families. A `select = ["E", "F", "I"]`
  copied from an old blog post silently disables hundreds of bug-catching rules.
- Pin ruff exactly (`ruff==0.17.6`). Minor releases can add default rules; upgrade deliberately
  with `uv lock --upgrade-package ruff` and fix the new findings in one commit.
- To restore pre-0.16 behavior in a legacy repo: `select = ["E4", "E7", "E9", "F"]`.

Recommended additions on top of the default (see the example pyproject):

| Prefix | Why |
|--------|-----|
| `S` | security: `subprocess(shell=True)`, `yaml.load`, `pickle`, hardcoded passwords, `random` for tokens |
| `DTZ` | naive `datetime.now()` / `strptime` without tz |
| `PTH` | `os.path` -> `pathlib` |
| `PT` | pytest idioms (`pytest.raises(match=...)`, fixtures) |
| `N` | naming conventions |
| `T20` | stray `print` |
| `PERF` | loop anti-patterns |
| `FAST` | FastAPI projects: `Annotated` deps, redundant `response_model` |
| `ANN` | public libraries: require annotations (pyright strict already enforces this) |

Default rules worth knowing because they catch real bugs: `B006` mutable default arg, `B008`
call in default arg, `E722` bare except, `BLE001` blind except, `S110` try-except-pass,
`RUF012` mutable class default, `ASYNC210/230/251` blocking HTTP/open/sleep in async functions,
`DTZ003` `datetime.utcnow()`, `UP006/UP007/UP040/UP046/UP047` modern typing syntax.

```bash
uv run ruff check --fix .        # lint + safe autofixes (includes import sorting)
uv run ruff format .             # formatter (black-compatible)
uv run ruff check --output-format=github .   # annotations in GitHub Actions
uv run ruff rule B006            # explain a rule
```

Suppressions (0.16+ syntax; legacy `# noqa: B006` still works):

```python
value = compute()  # ruff: ignore[PLW2901] reassigning loop var is intended here
# ruff: file-ignore[S311] non-cryptographic randomness for test data
# ruff: disable[E501]  ...block...  # ruff: enable[E501]
```

Always include the code and a reason. A bare `# noqa` hides every future finding on that line.

Markdown: ruff 0.16+ formats ```` ```python ```` blocks inside `.md` files when they are in the
file set. Add `extend-exclude = ["*.md"]` if docs contain intentionally invalid snippets.

## Pyright (default type checker)

```toml
[tool.pyright]
include = ["src", "tests"]
typeCheckingMode = "strict"
reportMissingTypeStubs = "none"
reportUnnecessaryTypeIgnoreComment = "error"
```

- Strict mode reports `Unknown` types from untyped libraries. Fix order: install stubs
  (`types-requests`, `pandas-stubs`), then wrap the untyped call in a small typed function, and
  only then `# pyright: ignore[reportUnknownMemberType]`.
- Annotate pytest fixtures: `def test_x(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None`.
  Unannotated fixtures make every attribute `Unknown` under strict.
- basedpyright is a fork with extra rules and a bundled Pylance-like LSP; a drop-in alternative.

## mypy (when you need plugins)

Use mypy when the project relies on a plugin (pydantic.mypy for `__init__` signatures, django-stubs).

```toml
[tool.mypy]
strict = true
warn_unreachable = true
enable_error_code = ["ignore-without-code", "redundant-expr", "truthy-bool", "possibly-undefined"]
plugins = ["pydantic.mypy"]

[[tool.mypy.overrides]]
module = ["untyped_lib.*"]
ignore_missing_imports = true
```

mypy 2.0 (May 2026) turned on `--local-partial-types` and `--strict-bytes` by default and added
parallel checking (`-n 8` / `--num-workers`, or `MYPY_NUM_WORKERS`); expect a few new errors when upgrading from 1.x.

## ty (Astral)

Very fast, still beta (0.0.x). `uv check` runs it experimentally. Fine as an extra local
feedback loop; keep pyright or mypy as the CI gate until ty reaches a stable release.

## pytest 9

```toml
[tool.pytest]                       # native TOML (pytest >= 9); [tool.pytest.ini_options] is the old form
strict = true                       # strict markers/config/xfail/parametrize ids
testpaths = ["tests"]
addopts = ["-ra", "--import-mode=importlib"]
filterwarnings = ["error"]
```

Practices:

```python
import pytest
from pathlib import Path

from acme.parse import parse_line, ParseError


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("a=1", ("a", 1)), (" b = 2 ", ("b", 2))],
    ids=["plain", "whitespace"],
)
def test_parse_line(raw: str, expected: tuple[str, int]) -> None:
    assert parse_line(raw) == expected


def test_parse_line_rejects_garbage() -> None:
    with pytest.raises(ParseError, match="missing '='"):   # always match=, or any ParseError passes
        parse_line("garbage")


def test_writes_report(tmp_path: Path) -> None:            # tmp_path, never a fixed /tmp path
    out = tmp_path / "report.txt"
    ...
```

- Plain `assert`; pytest rewrites it to show values. No `self.assertEqual`.
- Fixtures over setup/teardown; `yield` fixtures for cleanup; scope `session` only for
  expensive, immutable resources.
- `monkeypatch.setenv` / `monkeypatch.setattr` instead of `unittest.mock.patch` strings when
  possible; patch where the name is looked up, not where it is defined.
- Async tests: `anyio` pytest plugin (ships with anyio, `@pytest.mark.anyio`) or
  `pytest-asyncio` 1.x (`asyncio_mode = "auto"`; the old `event_loop` fixture is gone).
- Property-based tests (hypothesis) for parsers, serializers and anything with invariants.
- Coverage: `uv run pytest --cov --cov-report=term-missing`; use it to find untested branches,
  not as a target to game.

## pre-commit / prek

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.17.6
    hooks:
      - id: ruff-check
        args: [--fix]
      - id: ruff-format
  - repo: https://github.com/astral-sh/uv-pre-commit
    rev: 0.13.10
    hooks:
      - id: uv-lock            # keeps uv.lock in sync with pyproject
```

Keep the hook `rev` equal to the dev-group pin so local and CI agree. Type checking is too slow
for every commit in big repos; run it in CI.

## CI (GitHub Actions)

```yaml
name: ci
on: [push, pull_request]
jobs:
  check:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python: ["3.12", "3.13", "3.14"]   # libraries: every supported version; apps: just the deployed one
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v10
        with:
          enable-cache: true
          python-version: ${{ matrix.python }}
      - run: uv sync --locked
      - run: uv run ruff check --output-format=github .
      - run: uv run ruff format --check .
      - run: uv run pyright
      - run: uv run pytest --cov
```

Check the latest major tags of `actions/checkout` and `astral-sh/setup-uv` when copying.

## Checklist for a new repo

- [ ] ruff and type checker pinned in `[dependency-groups]`, config in pyproject.
- [ ] `ruff check`, `ruff format --check`, type check, tests all run in CI on `uv sync --locked`.
- [ ] No blanket `# noqa` / `# type: ignore`; each has a code and reason.
- [ ] `filterwarnings = ["error"]` so deprecations surface immediately.
- [ ] pre-commit (or prek) with ruff and uv-lock hooks.

Sources:
- https://astral.sh/blog/ruff-v0.16.0
- https://docs.astral.sh/ruff/rules/
- https://docs.astral.sh/ruff/settings/
- https://microsoft.github.io/pyright/#/configuration
- https://mypy.readthedocs.io/en/stable/config_file.html
- https://mypy.readthedocs.io/en/stable/changelog.html
- https://docs.pytest.org/en/stable/reference/customize.html
- https://docs.astral.sh/uv/guides/integration/github/
- https://docs.astral.sh/ty/
