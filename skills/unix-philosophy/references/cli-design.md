# CLI design (based on clig.dev - Command Line Interface Guidelines)

## Arguments and flags

- Prefer flags over positional args. Positional args only for the obvious primary object(s), e.g.
  `cp SRC... DST`, `grep PATTERN [FILE...]`. Two or more different kinds of positional = use flags.
- Every flag has a long form (`--output`); short forms (`-o`) only for frequently used flags.
- Accept multiple files where it makes sense (`tool *.csv`), and `-` meaning stdin/stdout.
- Order independence: `tool sub --flag` and `tool --flag sub` should both work where possible.
- Never read secrets from flags (`--password=...` leaks to `ps`, shell history, CI logs). Use
  `--password-file PATH`, stdin, or a credential store.
- Booleans: `--color/--no-color` style pairs, not `--color=false`.
- Use `--` to end option parsing so `tool -- -weird-filename` works (argparse and getopt handle it).

## Standard flag names (use these meanings, do not repurpose)

| Flag | Meaning |
|---|---|
| `-h`, `--help` | Help; print and exit 0. Ignore other args when present |
| `--version` | Version; print and exit 0 (avoid `-v` for version) |
| `-v`, `--verbose` | More output (repeatable `-vv`) |
| `-q`, `--quiet` | Less output |
| `-d`, `--debug` | Debug output |
| `-f`, `--force` | Skip confirmation / overwrite |
| `-n`, `--dry-run` | Show what would happen; change nothing |
| `-o`, `--output` | Output file |
| `-a`, `--all` | All items |
| `-p`, `--port` | Port |
| `-u`, `--user` | User |
| `--json` | JSON output |
| `--plain` | Plain, one-record-per-line text for `grep`/`awk` |
| `--no-input` | Never prompt; fail with a message naming the needed flag |
| `--no-color` | Disable color |

## Subcommands

- Use `noun verb` or `verb noun` consistently across the tool (`gh pr create`, `docker container ls`).
- No ambiguous near-synonyms (`update` vs `upgrade`) for different actions.
- No catch-all default subcommand that guesses; it blocks adding subcommands later.
- Abbreviations of subcommands are a compatibility trap - avoid arbitrary prefix matching.

## Help text

- `tool` with missing required args: print concise usage + one example + "see --help", exit 2.
- `--help`: description, usage, common examples first, then all flags grouped, then link to docs.
- Lead with examples. Users copy examples, not grammar.
- Suggest corrections for typos (`Did you mean 'status'?`) but do not auto-run them.

## Output

- Human-readable by default when stdout is a TTY; stable formats via `--json` / `--plain`.
- stdout: the result. stderr: logs, progress, warnings, errors. Test it: `tool > /dev/null` should show
  only diagnostics; `tool 2>/dev/null | jq .` should just work.
- Print something within ~100 ms (before network calls) so the tool doesn't look hung; show progress for
  long operations, on stderr, and only when stderr is a TTY.
- On success, say little. When state changed, tell the user what changed (`Created branch feat/x`).
- Suggest the next command where useful (`git` does this well).
- Color only for meaning (errors red, success green), never required to understand the output.
  Disable when: not a TTY (check stdout and stderr separately), `NO_COLOR` set and non-empty,
  `TERM=dumb`, `--no-color`.
- Pager (`less -FIRX`) only when stdout is a TTY and output is long.
- JSON output: a single top-level object or array, or JSON Lines for streams. Keep field names stable;
  add fields, never rename/remove without a major version.

## Errors

- Write errors for humans: what happened, why, how to fix. `Can't write to out.csv: permission denied.
  Try --output to choose another path.`
- Put the most important information last (it's what's visible) and keep it short.
- Unexpected errors: show a short message plus where a traceback/debug log was written, and how to
  report it. Print full tracebacks only with `--debug`.
- Group repeated errors ("37 files failed, first: ...") instead of 37 identical lines.

## Exit codes

- 0 success, non-zero failure. 2 for usage errors (argparse default). Document any other codes you
  define and keep them stable.
- Partial success (some items failed) is failure: exit non-zero and report which.
- Don't use exit codes > 125 for your own meanings: 126/127 are shell errors, 128+N signal deaths.

## Interactivity

- Prompt only if stdin is a TTY. With `--no-input` or no TTY, fail and name the flag to pass instead.
- Every prompt has a flag/arg equivalent.
- Confirmations scale with danger: mild = none; moderate (delete files) = y/N prompt or `--force`;
  severe (delete a production database) = type the resource name or pass `--confirm=<name>`.
- Passwords: disable echo (`getpass.getpass`, `read -rs`).

## Robustness

- Validate all input before changing anything.
- Idempotent operations: running twice yields the same state as once (`mkdir -p`, `ln -sfn`, upserts,
  "ensure" semantics). Re-running after a crash resumes rather than duplicates.
- Crash-only design: be able to exit immediately at any point; do cleanup/recovery on next start.
- Network calls get timeouts (default seconds, not infinite) and clear messages on failure.
- Ctrl-C: exit promptly, print that you are stopping, put a timeout on cleanup; a second Ctrl-C skips it.
  Exit with 130 after SIGINT.

## Configuration precedence (highest first)

1. Flags
2. Environment variables (`MYTOOL_*`)
3. Project config (`./.mytool.toml`, `pyproject.toml [tool.mytool]`)
4. User config (`$XDG_CONFIG_HOME/mytool/config.toml`, default `~/.config/mytool/`)
5. System config (`/etc/mytool/`)

Follow XDG: config in `$XDG_CONFIG_HOME` (~/.config), cache in `$XDG_CACHE_HOME` (~/.cache), data in
`$XDG_DATA_HOME` (~/.local/share), state in `$XDG_STATE_HOME` (~/.local/state). Never litter `$HOME`
with dotfiles for new tools.

Respect standard env vars: `NO_COLOR`, `TERM`, `PAGER`, `EDITOR`/`VISUAL`, `TMPDIR`, `HOME`,
`HTTP(S)_PROXY`/`NO_PROXY`, `COLUMNS`/`LINES`, `DEBUG`.

## Future-proofing

- Changes to flags/subcommands/JSON shape are breaking changes: deprecate first (warn on stderr), remove
  in the next major.
- Human output may change freely; tell scripts to use `--json`/`--plain`.
- Don't allow arbitrary abbreviations of long flags you may want to add later.

## Checklist for a new CLI

- [ ] `--help`, `--version`, usage on bad args with exit 2
- [ ] Results on stdout, everything else on stderr
- [ ] Non-zero exit on any failure, including partial failure
- [ ] `--json` if anyone will parse the output
- [ ] Works with stdin/`-` and in a pipe (no color, no prompts, no progress bars when not a TTY)
- [ ] `--dry-run` and confirmation/`--force` for destructive actions
- [ ] No secrets in flags
- [ ] Timeouts on network calls; Ctrl-C exits promptly
- [ ] Idempotent re-runs

Sources:
- https://clig.dev/
- https://no-color.org/
- https://specifications.freedesktop.org/basedir-spec/latest/
- https://man.freebsd.org/cgi/man.cgi?query=sysexits
- https://docs.python.org/3/library/argparse.html
