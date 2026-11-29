---
description: Unix philosophy and CLI/shell craft - McIlroy and Raymond's rules, composable filters, text streams, clig.dev CLI design (flags, exit codes, stdout/stderr, --json), robust bash (strict mode, quoting, traps, shellcheck), when to switch to Python, 12-factor apps. Use when writing CLIs, shell scripts, pipelines or service config.
---

# Unix philosophy

McIlroy: "Write programs that do one thing and do it well. Write programs to work together. Write
programs to handle text streams, because that is a universal interface."

## Core rules

- Build small tools that read stdin/args and write stdout; let the shell compose them. Never build a
  monolithic tool with a menu when a pipeline of existing tools does the job.
- Primary output goes to stdout; logs, progress, warnings and errors go to stderr - so `tool | next`
  never feeds diagnostics into the next program.
- Exit 0 on success, non-zero on failure, always. Scripts and CI rely on it; printing "ERROR" and exiting
  0 is a bug.
- Be silent on success (rule of silence). Print only what the caller asked for; add `-v` for more.
- Offer `--json` (stable, machine-readable) when output will be parsed; human formatting may change.
- Every interactive prompt needs a flag equivalent; never prompt when stdin is not a TTY or with
  `--no-input`.
- Make commands idempotent and safe to re-run; destructive actions need confirmation or `--force`,
  and offer `--dry-run`.
- Disable color when stdout is not a TTY, `NO_COLOR` is set, or `TERM=dumb`.
- Never accept secrets as flags (they leak into `ps` and shell history); use stdin, a file or the env
  of a secrets manager.
- Bash scripts start with `#!/usr/bin/env bash` and `set -Eeuo pipefail`; quote every expansion
  (`"$var"`, `"$@"`); pass shellcheck with zero warnings.
- Switch from bash to Python when a script needs data structures, JSON beyond one `jq` call, error
  handling per item, more than ~100 lines, or tests.
- Services follow 12-factor: config from env, logs to stdout, stateless processes, graceful SIGTERM.

## Decision tables

| Need | Use |
|---|---|
| Glue 3-5 existing commands, < ~100 lines | bash (strict mode + shellcheck) |
| Parse JSON once | `jq` in bash |
| Loops with state, retries, JSON/CSV/HTTP, tests | Python (stdlib `argparse`, `subprocess.run(check=True)`) |
| Distributable CLI with subcommands | Python `argparse` (zero deps) or Typer; TS: `node:util` `parseArgs` or commander |
| Portable to dash/busybox/alpine | POSIX `sh`, no bashisms (`checkbashisms`, shellcheck `-s sh`) |
| Long-running service | 12-factor process, not a script loop |

| Output kind | Destination | Format |
|---|---|---|
| Result data | stdout | Human table by default; `--json` / `--plain` for machines |
| Progress, logs, warnings | stderr | Human text; structured JSON logs for services |
| Errors | stderr + non-zero exit | What failed, why, how to fix |

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | General failure |
| 2 | Usage error (bad flags/args) - argparse and bash builtins use this |
| 64-78 | BSD `sysexits.h` (64 usage, 65 data, 66 no input, 69 unavailable, 70 software, 73 can't create, 74 I/O, 75 temp fail, 77 no perm, 78 config) - optional, document if used |
| 126 / 127 | Not executable / command not found (shell) |
| 128+N | Killed by signal N (130 = SIGINT, 143 = SIGTERM) |

## References

- `${CLAUDE_SKILL_DIR}/references/principles.md` - read when designing a tool or pipeline: McIlroy, Raymond's 17 rules, Pike, Gancarz, with modern examples.
- `${CLAUDE_SKILL_DIR}/references/cli-design.md` - read when designing a CLI's interface: args vs flags, standard flag names, help, output, exit codes, prompts, config precedence, signals.
- `${CLAUDE_SKILL_DIR}/references/bash-robust.md` - read before writing any bash script: strict mode and its traps, quoting, arrays, traps/cleanup, temp files, locking, portable idioms.
- `${CLAUDE_SKILL_DIR}/references/shellcheck.md` - read when fixing shellcheck warnings or reviewing shell code; the common SC codes with fixes and CI setup.
- `${CLAUDE_SKILL_DIR}/references/python-cli.md` - read when a script outgrows bash or when building a CLI in Python/TS: argparse/Typer/parseArgs templates, subprocess safety, uv script metadata.
- `${CLAUDE_SKILL_DIR}/references/text-pipelines.md` - read when processing text/CSV/JSON on the command line: grep/sed/awk/sort/jq idioms, NUL-safe pipelines, performance.
- `${CLAUDE_SKILL_DIR}/references/twelve-factor.md` - read when configuring or deploying a service: the 12 factors with concrete FastAPI/Node/Docker practice.
- `${CLAUDE_SKILL_DIR}/examples/script-template.sh` - copy as the starting point for a new bash script.
- `${CLAUDE_SKILL_DIR}/examples/cli_template.py` - copy as the starting point for a new Python CLI.

## Related skills

- `design-principles` - the same small-and-composable ideas at function/module level.
- `software-architecture` - service boundaries and deployment shape.
