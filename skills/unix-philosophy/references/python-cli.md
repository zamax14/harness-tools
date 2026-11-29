# CLIs and scripts in Python (and TypeScript)

## Choosing the parser

| Case | Use | Why |
|---|---|---|
| Single-file script, few flags | `argparse` (stdlib) | Zero deps, `--help`, exit 2 on usage errors |
| Installed tool with many subcommands, type-hint driven | Typer (on Click) | Less boilerplate, completions, rich help |
| Existing Click codebase | Click | Don't mix frameworks |
| Node/TS script | `node:util` `parseArgs` (stable since Node 20) | Zero deps |
| Node/TS distributable CLI with subcommands | commander | De-facto standard, typed |

Default to argparse for scripts; reach for Typer only when subcommands/completions pay for the dependency.

## Single-file scripts with uv (PEP 723 inline metadata)

```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.28"]
# ///
"""Fetch a URL and print its status. Example: ./status.py https://example.com"""
```

- `uv run --script status.py` (or `chmod +x` and run it) creates an isolated env with the deps.
- Add deps with `uv add --script status.py httpx`. Lock with `uv lock --script status.py`.
- No deps? Skip the block and use `#!/usr/bin/env python3`.

## Installed CLIs (pyproject)

```toml
[project]
name = "mytool"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = []

[project.scripts]
mytool = "mytool.cli:main"

[build-system]
requires = ["uv_build>=0.13.10,<0.14"]   # match your uv version; `uv init --package` writes it
build-backend = "uv_build"
```

`uv tool install .` (or `uv tool install git+https://...`) puts `mytool` on PATH in its own env.
`uvx mytool` runs it without installing.

## Structure

- `main(argv: list[str] | None = None) -> int` parses args and returns the exit code; the module ends
  with `if __name__ == "__main__": sys.exit(main())`. Tests call `main([...])` directly.
- Core logic in plain functions that take typed values and return data - no `print`, no `sys.exit`
  inside (functional core). The CLI layer formats and prints.
- Expected errors: a small exception type caught in `main`, printed as one line to stderr, exit 1.
  Unexpected errors: let them raise (traceback) only with `--debug`; otherwise print a one-liner.
- Logging to stderr via `logging.basicConfig(stream=sys.stderr, level=...)`; `-v` raises the level.

See `${CLAUDE_SKILL_DIR}/examples/cli_template.py` for a complete runnable template.

## subprocess safety

```python
import subprocess

# Bad: shell=True with interpolated input -> command injection; errors ignored
subprocess.run(f"git log {branch}", shell=True)

# Good: argument list, check=True raises CalledProcessError on non-zero, capture text, timeout
result = subprocess.run(
    ["git", "log", "--oneline", "--", branch],
    check=True, capture_output=True, text=True, timeout=30,
)
lines = result.stdout.splitlines()
```

- Never `shell=True` with any external input. If you need a pipeline, chain `subprocess.run` calls or do
  the filtering in Python.
- Pass `--` before user-provided paths so they cannot be interpreted as flags.
- `shutil.which("git")` to check availability with a clear error.
- For streaming output, `subprocess.Popen(..., stdout=PIPE, text=True)` and iterate `proc.stdout`; always
  `wait()` and check `returncode`.

## Files and paths

- `pathlib.Path` everywhere; `Path.read_text(encoding="utf-8")` - always pass encoding.
- Atomic write: write to `tempfile.NamedTemporaryFile(dir=target.parent, delete=False)`, flush,
  `os.fsync`, then `os.replace(tmp, target)`.
- Temp dirs: `with tempfile.TemporaryDirectory() as d:` (auto-cleanup).
- Config/cache locations: XDG (`platformdirs` if you need cross-platform; else
  `Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))`).

## TTY, color, prompts

```python
import os, sys

def use_color(stream=sys.stdout) -> bool:
    return stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"

def can_prompt(no_input: bool) -> bool:
    return not no_input and sys.stdin.isatty()
```

Python 3.14 added `ArgumentParser(color=True)` (default on; honors `NO_COLOR`/`FORCE_COLOR` and TTY
detection) and `suggest_on_error` ("maybe you meant ..."; default off in 3.14, on in 3.15). Pass
`suggest_on_error=True` explicitly when targeting 3.14. Python < 3.14 raises `TypeError` on
both kwargs, so use them only when `requires-python >= 3.14`.

## Signals

- Ctrl-C raises `KeyboardInterrupt`: catch it in `main`, print `Interrupted` to stderr, return 130.
- When writing to a pipe that closes (`| head`), Python raises `BrokenPipeError`. For filters, either
  `signal.signal(signal.SIGPIPE, signal.SIG_DFL)` at startup (POSIX only) or catch `BrokenPipeError`,
  then `os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())` and exit 1 (pattern from the
  Python `signal` docs).
- Long-running processes: handle SIGTERM for graceful shutdown (see `twelve-factor.md`).

## Testing a CLI

```python
from mytool.cli import main

def test_json_output(capsys, tmp_path):
    f = tmp_path / "in.txt"
    f.write_text("a\nb\n", encoding="utf-8")
    assert main([str(f), "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == {"lines": 2}
    assert err == ""

def test_missing_file_exit_code(capsys):
    assert main(["/nope"]) == 1
    assert "nope" in capsys.readouterr().err
```

argparse calls `sys.exit(2)` on usage errors: test with `pytest.raises(SystemExit)` and check `.code == 2`.

## TypeScript CLI (Node 22+)

```ts
#!/usr/bin/env node
import { parseArgs } from "node:util";
import { readFile } from "node:fs/promises";

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    json: { type: "boolean", default: false },
    help: { type: "boolean", short: "h" },
  },
});

if (values.help || positionals.length === 0) {
  console.error("Usage: count [--json] FILE...");
  process.exit(values.help ? 0 : 2);
}

let failed = false;
for (const file of positionals) {
  try {
    const n = (await readFile(file, "utf8")).split("\n").filter(Boolean).length;
    console.log(values.json ? JSON.stringify({ file, lines: n }) : `${n}\t${file}`);
  } catch (e) {
    console.error(`count: ${file}: ${(e as Error).message}`);
    failed = true;
  }
}
process.exitCode = failed ? 1 : 0;   // let stdout flush instead of process.exit()
```

`console.log` -> stdout, `console.error` -> stderr. Prefer `process.exitCode = n` over `process.exit(n)`
so pending writes to a pipe are not truncated. Run TS directly with Node's type stripping (on by default
since 22.18 / 23.6, stable in 24.12 / 25.2): erasable syntax only (no `enum`, parameter properties,
decorators), `tsconfig.json` ignored, `import type` required, explicit `.ts` extensions. Otherwise use
`tsx`.

Sources:
- https://docs.python.org/3/library/argparse.html
- https://docs.python.org/3/library/subprocess.html
- https://docs.python.org/3/library/signal.html#note-on-sigpipe
- https://peps.python.org/pep-0723/
- https://docs.astral.sh/uv/guides/scripts/
- https://docs.astral.sh/uv/concepts/build-backend/
- https://typer.tiangolo.com/
- https://nodejs.org/api/util.html#utilparseargsconfig
- https://nodejs.org/api/typescript.html
