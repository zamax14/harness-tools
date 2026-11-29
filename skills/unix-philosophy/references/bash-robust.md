# Robust bash

Bash is for gluing commands. Write it defensively, keep it short, lint it with shellcheck, and move to
Python when the script starts needing real data structures (see `python-cli.md`).

## Header

```bash
#!/usr/bin/env bash
set -Eeuo pipefail
shopt -s inherit_errexit   # bash >= 4.4: command substitutions inherit set -e
IFS=$'\n\t'                # optional: no word splitting on spaces (be aware it changes "$*" joining)
```

What each does:
- `-e` (errexit): exit when a command fails. See pitfalls below - it is a seatbelt, not error handling.
- `-u` (nounset): referencing an unset variable is an error. Use `${VAR:-default}` for optional vars.
- `-o pipefail`: a pipeline fails if any stage fails, not just the last.
- `-E` (errtrace): the `ERR` trap fires inside functions and subshells too.
- `inherit_errexit`: without it, `x=$(false; echo hi)` continues past `false` inside `$(...)`.

macOS ships bash 3.2 (no `inherit_errexit`, no `mapfile`, no associative arrays). If the script must run
there, either require Homebrew bash (`#!/usr/bin/env bash` picks it up when first in PATH) or stay
within 3.2 features.

## `set -e` pitfalls (BashFAQ/105)

`-e` is ignored in these contexts - failures there do NOT stop the script:
- The condition of `if`, `while`, `until`; any command in a `&&` / `||` list except the last.
- Any command prefixed with `!`.
- A function called from any of the above - the whole function body runs with `-e` disabled.

```bash
check() { false; echo "still running"; }
if check; then echo ok; fi        # prints "still running" and "ok"
check || echo failed              # prints "still running", never "failed"
```

Other traps:
- `local x=$(cmd)` / `export x=$(cmd)` / `readonly x=$(cmd)`: exit status of `cmd` is lost (status is
  that of `local`). Split it (shellcheck SC2155):
  ```bash
  local out
  out=$(cmd)
  ```
- `((count++))` returns 1 when the old value is 0 and kills the script. Use `count=$((count + 1))` or
  `((count++)) || true`.
- `[[ -n $x ]] && do_thing` as the *last* line of a function makes the function return 1 when `x` is
  empty. Use `if`.
- `grep` returns 1 on "no match" - under `pipefail` that fails the pipeline. Write
  `grep pat file || true` when no-match is acceptable, or check `$?` explicitly against 1 vs 2+.
- `cmd | head -1` can make `cmd` die with SIGPIPE (status 141), failing the pipeline under pipefail.
  Prefer tools' own limits (`grep -m1`, `awk 'NR==1{print; exit}'`) or tolerate it.

For critical steps, check explicitly instead of trusting `-e`:

```bash
if ! out=$(curl -fsS --max-time 10 "$url"); then
  die "fetch failed: $url"
fi
```

## Quoting

- Quote every expansion: `"$var"`, `"${arr[@]}"`, `"$(cmd)"`. Unquoted expansions are word-split and
  glob-expanded (SC2086). The only common exception is inside `[[ ]]` and assignments, but quoting there
  is harmless - just always quote.
- `"$@"` passes arguments through intact; `$*` and `$@` unquoted are almost always bugs.
- Use `$(...)` not backticks.
- Use `[[ ]]` in bash (no word splitting, `=~` regex, `&&` inside); `[ ]` only in POSIX sh.
- Use `printf '%s\n' "$x"` instead of `echo "$x"` when `$x` may start with `-` or contain backslashes.
- Prefix option-like filenames: `rm -- "$file"` or `rm "./$file"`.

## Variables and arrays

```bash
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_DIR                  # separate from the assignment (SC2155)
name="${1:?usage: $0 NAME}"           # required positional with message
level="${LOG_LEVEL:-info}"            # optional env with default

files=()                               # build commands as arrays, never as strings
files+=("a file.txt" "b.txt")
cmd=(rsync -a --delete)
[[ $dry_run == 1 ]] && cmd+=(--dry-run)
"${cmd[@]}" "${files[@]}" dest/

mapfile -t lines < <(git ls-files '*.py')   # bash 4+: read lines into array safely
declare -A seen=()                          # associative array
```

Never `eval` a string built from input. Never `cmd="ls $dir"; $cmd`.

## Iterating files safely

```bash
# Glob (no ls parsing, SC2045)
shopt -s nullglob
for f in ./data/*.csv; do
  process "$f"
done

# Recursive, any filename (spaces, newlines): NUL-delimited
find . -name '*.log' -print0 | while IFS= read -r -d '' f; do
  gzip -- "$f"
done

# Or let find run it in batches
find . -name '*.log' -exec gzip -- {} +

# Reading lines from a file
while IFS= read -r line; do
  printf 'got: %s\n' "$line"
done < input.txt
```

Note: a `while` loop on the right side of a pipe runs in a subshell; variables set inside are lost.
Use `done < <(cmd)` (process substitution) when you need them after the loop.

## Functions, logging, errors

```bash
log()  { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }
die()  { log "ERROR: $*"; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "missing dependency: $1"; }

need jq
need curl
```

- All diagnostics to stderr (`>&2`). stdout is for the result.
- `command -v` (not `which`) to test for a program.
- Functions use `local` for every variable.
- Keep `main "$@"` at the bottom so the whole file is parsed before anything runs (a partially
  downloaded `curl | bash` script then cannot execute half a command).

## Traps and cleanup

```bash
tmpdir="$(mktemp -d)"
cleanup() {
  local rc=$?
  rm -rf -- "$tmpdir"
  exit "$rc"
}
trap cleanup EXIT
trap 'log "failed at line $LINENO: $BASH_COMMAND"' ERR
trap 'exit 130' INT
trap 'exit 143' TERM
```

- `EXIT` trap runs on normal exit, `exit N`, and after `set -e` failures; signals reach it because the
  INT/TERM traps call `exit`.
- Always `mktemp` (never fixed `/tmp/foo` - race and symlink attacks). Respect `TMPDIR` (mktemp does).
- `rm -rf -- "$var"` with `-u` set protects against `rm -rf /` from an unset variable; add
  `${var:?}` for extra safety: `rm -rf -- "${tmpdir:?}/"*`.

## Locking, idempotency, retries

```bash
# Single instance (util-linux flock)
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/myjob.lock"
flock -n 9 || die "another instance is running"

# Idempotent operations
mkdir -p -- "$dir"
ln -sfn -- "$target" "$link"
grep -qxF -- "$line" "$file" || printf '%s\n' "$line" >> "$file"

# Retry with backoff
retry() {
  local n=0 max=5 delay=1
  until "$@"; do
    n=$((n + 1))
    (( n >= max )) && return 1
    sleep "$delay"; delay=$((delay * 2))
  done
}
retry curl -fsS --max-time 10 -o out.json "$url"
```

Atomic writes: write to a temp file in the same directory, then `mv` (rename is atomic on one filesystem).

```bash
tmp="$(mktemp "${out}.XXXXXX")"
generate > "$tmp"
mv -f -- "$tmp" "$out"
```

## curl/HTTP in scripts

Always `curl -fsSL --max-time N`: `-f` fails on HTTP >= 400, `-sS` silent but shows errors, `-L` follows
redirects, `--max-time` prevents hangs. Add `--retry 3 --retry-connrefused` for flaky networks.

## Argument parsing

For a few flags, a `while`/`case` loop is clearest (getopts has no long options):

```bash
usage() { printf 'Usage: %s [-n|--dry-run] [-v] FILE...\n' "${0##*/}"; }
dry_run=0 verbose=0
while (($#)); do
  case $1 in
    -n|--dry-run) dry_run=1 ;;
    -v|--verbose) verbose=1 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) usage >&2; exit 2 ;;
    *) break ;;
  esac
  shift
done
(($# >= 1)) || { usage >&2; exit 2; }
```

## When to stop writing bash

Move to Python (or TS) when any is true:
- More than ~100 lines, or more than a couple of functions with logic.
- You need lists of records, nested data, or JSON beyond a single `jq` filter.
- Per-item error handling, retries with state, concurrency control.
- Arithmetic beyond integers, dates/timezones, string parsing with many cases.
- It needs unit tests, or must run on Windows.

Google's Shell Style Guide uses the same threshold: shell for small utilities and wrappers; if the
script is more than ~100 lines or uses non-straightforward control flow, rewrite it in a structured
language.

## Formatting and linting

- `shellcheck` with zero warnings (see `shellcheck.md`).
- `shfmt -i 2 -ci -w` for formatting (indent 2, indent case bodies).
- File extension `.sh` for libraries; executables may omit it. `chmod +x`.

Sources:
- https://mywiki.wooledge.org/BashFAQ/105
- https://mywiki.wooledge.org/BashPitfalls
- https://www.gnu.org/software/bash/manual/bash.html#The-Set-Builtin
- https://www.gnu.org/software/bash/manual/bash.html#The-Shopt-Builtin
- https://google.github.io/styleguide/shellguide.html
- https://www.shellcheck.net/wiki/
- https://github.com/mvdan/sh
