#!/usr/bin/env bash
# Template: replace the description, flags and main body. Passes shellcheck.
# Usage: script-template.sh [-n|--dry-run] [-v|--verbose] FILE...
set -Eeuo pipefail
shopt -s inherit_errexit nullglob

PROG="${0##*/}"
readonly PROG
dry_run=0
verbose=0

usage() {
  cat <<EOF
Usage: $PROG [options] FILE...

Count non-empty lines in each FILE and print "<count><TAB><file>".

Options:
  -n, --dry-run   Show what would be done, change nothing
  -v, --verbose   Log progress to stderr
  -h, --help      Show this help

Example:
  $PROG data/*.csv | sort -rn | head
EOF
}

log() { ((verbose)) && printf '%s: %s\n' "$PROG" "$*" >&2 || true; }
die() {
  printf '%s: error: %s\n' "$PROG" "$*" >&2
  exit 1
}
need() { command -v "$1" >/dev/null 2>&1 || die "missing dependency: $1"; }

tmpdir=""
cleanup() {
  local rc=$?
  [[ -n $tmpdir ]] && rm -rf -- "$tmpdir"
  exit "$rc"
}
trap cleanup EXIT
trap 'printf "%s: failed at line %s: %s\n" "$PROG" "$LINENO" "$BASH_COMMAND" >&2' ERR
trap 'exit 130' INT
trap 'exit 143' TERM

parse_args() {
  while (($#)); do
    case $1 in
      -n | --dry-run) dry_run=1 ;;
      -v | --verbose) verbose=1 ;;
      -h | --help)
        usage
        exit 0
        ;;
      --)
        shift
        break
        ;;
      -*)
        printf '%s: unknown option: %s\n' "$PROG" "$1" >&2
        usage >&2
        exit 2
        ;;
      *) break ;;
    esac
    shift
  done
  (($# >= 1)) || {
    usage >&2
    exit 2
  }
  files=("$@")
}

process() {
  local f=$1 n
  [[ -r $f ]] || {
    printf '%s: cannot read: %s\n' "$PROG" "$f" >&2
    return 1
  }
  if ((dry_run)); then
    log "would count $f"
    return 0
  fi
  n=$(grep -c . -- "$f" || true) # grep exits 1 when count is 0
  printf '%s\t%s\n' "$n" "$f"
}

main() {
  local files=() failed=0 f
  parse_args "$@"
  tmpdir="$(mktemp -d)"
  log "processing ${#files[@]} file(s), scratch in $tmpdir"
  for f in "${files[@]}"; do
    process "$f" || failed=$((failed + 1))
  done
  ((failed == 0)) || die "$failed file(s) failed"
}

main "$@"
