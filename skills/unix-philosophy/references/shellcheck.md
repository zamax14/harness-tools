# ShellCheck: common warnings and fixes

Run `shellcheck script.sh` on every shell file; treat warnings as errors in CI. Install: `apt install
shellcheck`, `brew install shellcheck`, or the `shellcheck-py` package (`uvx shellcheck-py`-style
wrappers / pre-commit hook).

## The codes you will see most

| Code | Problem | Fix |
|---|---|---|
| SC2086 | Unquoted variable: word splitting + globbing | `"$var"` |
| SC2046 | Unquoted `$(...)`: splits into many args | `"$(cmd)"`, or `mapfile -t arr < <(cmd)` for lists |
| SC2068 | Unquoted `$@` / `${arr[@]}` | `"$@"`, `"${arr[@]}"` |
| SC2155 | `local x=$(cmd)` hides `cmd` exit status | `local x; x=$(cmd)` |
| SC2164 | `cd dir` without failure handling | `cd dir \|\| exit` (or rely on `set -e` and still prefer explicit) |
| SC2181 | `cmd; if [ $? -ne 0 ]` | `if ! cmd; then` |
| SC2006 | Backticks | `$(...)` |
| SC2034 | Variable assigned but unused | Delete it, `export` it, or `# shellcheck disable=SC2034` if sourced elsewhere |
| SC2162 | `read` without `-r` mangles backslashes | `read -r` (and `IFS= read -r` to keep whitespace) |
| SC2045 | `for f in $(ls ...)` | `for f in ./*.ext` with `shopt -s nullglob` |
| SC2010 / SC2012 | Parsing `ls` output | Globs or `find -print0` |
| SC2207 | `arr=( $(cmd) )` | `mapfile -t arr < <(cmd)` |
| SC2128 | Expanding an array without index (`$arr`) gives only element 0 | `"${arr[@]}"` |
| SC2115 | `rm -rf "$dir/"` with possibly empty var | `rm -rf -- "${dir:?}/"` |
| SC2002 | Useless `cat file \| cmd` | `cmd < file` (style; fine to ignore in readable pipelines) |
| SC2016 | Expression in single quotes won't expand | Intended for `jq`/`awk` programs - then disable with a comment |
| SC2029 | `ssh host "cmd $var"` expands locally | Intended? quote/escape, or `printf %q` |
| SC2154 | Variable referenced but not assigned | Typo, or comes from env/sourced file: `: "${VAR:?}"` |
| SC1090 / SC1091 | Can't follow a `source` | `# shellcheck source=lib/common.sh` or run with `-x` |
| SC2039 / SC3xxx | Bashism in a `#!/bin/sh` script | Use bash shebang or POSIX syntax |
| SC2317 | Command appears unreachable (often trap handlers) | Ignore for functions invoked via `trap` |

## Examples

```bash
# SC2086 / SC2068
rm $files            # bad: "my file" becomes two args, * expands
rm -- "${files[@]}"  # good

# SC2155
local version=$(git describe)   # bad: failure ignored even with set -e
local version
version=$(git describe)         # good

# SC2181
make; if [ $? -ne 0 ]; then echo fail; fi    # bad
if ! make; then echo fail >&2; exit 1; fi    # good

# SC2207
pkgs=( $(jq -r '.[]' list.json) )            # bad: splits on spaces, globs
mapfile -t pkgs < <(jq -r '.[]' list.json)   # good
```

## Directives

Disable narrowly, on the line, with a reason:

```bash
# shellcheck disable=SC2016  # $1 is for awk, not the shell
awk '{ print $1 }' file
```

Project-wide settings in `.shellcheckrc` at the repo root:

```text
# .shellcheckrc
shell=bash
external-sources=true
enable=require-variable-braces,check-unassigned-uppercase,avoid-nullary-conditions
```

Optional checks worth enabling (`shellcheck --list-optional`): `require-variable-braces`,
`check-unassigned-uppercase`, `avoid-nullary-conditions`, `quote-safe-variables`,
`check-extra-masked-returns`, `check-set-e-suppressed` (warns when `set -e` is disabled by calling a function in a
condition).

## CI and editor

pre-commit (`.pre-commit-config.yaml`):

```yaml
repos:
  - repo: https://github.com/shellcheck-py/shellcheck-py
    rev: v0.11.0.1          # pin; bump with `pre-commit autoupdate`
    hooks:
      - id: shellcheck
  - repo: https://github.com/scop/pre-commit-shfmt
    rev: v3.14.1-1
    hooks:
      - id: shfmt
        args: [-i, "2", -ci]
```

GitHub Actions without pre-commit (shellcheck is preinstalled on ubuntu runners):

```yaml
- name: shellcheck
  run: git ls-files -z '*.sh' | xargs -0 --no-run-if-empty shellcheck -x
```

Editors: the bash-language-server (VS Code "Bash IDE", neovim `bashls`) runs shellcheck inline.

## What shellcheck will not catch

- Logic errors under `set -e` in conditional contexts (partly: `check-set-e-suppressed`).
- Unsafe `eval`, injection via unvalidated input into `ssh`/`sql`/`sed` expressions.
- Missing timeouts on network calls, missing locking, non-atomic writes.
- Portability across GNU vs BSD tools (`sed -i ''` vs `sed -i`, `date -d`, `readlink -f`).
  For portable in-place edits use `perl -pi -e` or write to a temp file and `mv`.

Sources:
- https://www.shellcheck.net/wiki/
- https://github.com/koalaman/shellcheck
- https://github.com/koalaman/shellcheck/wiki/Directive
- https://github.com/koalaman/shellcheck/blob/master/shellcheck.1.md
- https://github.com/shellcheck-py/shellcheck-py
- https://github.com/mvdan/sh
