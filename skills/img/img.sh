#!/usr/bin/env bash
# Generate or edit a raster image with Codex's built-in image_gen tool (ChatGPT subscription, no API key).
# Usage: img.sh "<prompt>" <out.png> [--ref IMG]... [--edit IMG] [--aspect square|landscape|portrait] [--transparent]
# Prints the saved path and its size. Never overwrites: an existing <out> becomes <out>-v2, -v3...
set -euo pipefail

die() { echo "img.sh: $*" >&2; exit 1; }
usage() { sed -n '2,4p' "$0" | cut -c3-; exit "${1:-0}"; }

PROMPT="" OUT="" REFS=() EDIT="" ASPECT="" TRANSPARENT=0
while [[ $# -gt 0 ]]; do
  case $1 in
    --ref)         REFS+=("${2:?--ref needs a file}"); shift ;;
    --edit)        EDIT=${2:?--edit needs a file}; shift ;;
    --aspect)      ASPECT=${2:?--aspect needs a value}; shift ;;
    --transparent) TRANSPARENT=1 ;;
    -h|--help)     usage ;;
    --*)           die "unknown option: $1" ;;
    *)             if [[ -z $PROMPT ]]; then PROMPT=$1; elif [[ -z $OUT ]]; then OUT=$1; else die "too many arguments"; fi ;;
  esac
  shift
done
[[ -n $PROMPT && -n $OUT ]] || usage 1
[[ $PROMPT == - ]] && PROMPT=$(cat)
[[ -z $ASPECT || $ASPECT =~ ^(square|landscape|portrait)$ ]] || die "--aspect must be square, landscape or portrait"
command -v codex >/dev/null || die "codex CLI not found (npm i -g @openai/codex, then 'codex login')"
IMGS=("${REFS[@]}"); [[ -n $EDIT ]] && IMGS+=("$EDIT")
for f in "${IMGS[@]}"; do [[ -f $f ]] || die "image not found: $f"; done

# Absolute output path, versioned instead of overwritten.
[[ $(basename "$OUT") == *.* ]] || OUT="$OUT.png"
mkdir -p "$(dirname "$OUT")"
OUT="$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
if [[ -e $OUT ]]; then
  stem=${OUT%.*} ext=${OUT##*.} n=2
  while [[ -e $stem-v$n.$ext ]]; do n=$((n + 1)); done
  OUT="$stem-v$n.$ext"
fi

# The instructions Codex gets: straight to image_gen, no skill reading, no code drawing.
task="Call your built-in image_gen tool directly (do not read skill files, do not use the CLI/API fallback, do not draw it with code)."
if [[ -n $EDIT ]]; then task+=" Edit the attached image: $PROMPT"; else task+=" Generate: $PROMPT"; fi
[[ ${#REFS[@]} -gt 0 ]] && task+=" Use the attached reference image(s) only for style, composition and mood."
[[ -n $ASPECT ]] && task+=" Aspect: $ASPECT."
((TRANSPARENT)) && task+=" Transparent background; preserve the alpha channel."
task+=" Then copy the generated file to $OUT and reply with only that path."

# The prompt goes first: codex -i takes several values and would swallow a trailing prompt.
args=(exec "$task" --skip-git-repo-check --ephemeral -s workspace-write -C "$(dirname "$OUT")" --json)
for f in "${IMGS[@]}"; do args+=(-i "$(realpath "$f")"); done
LOG=$(mktemp); trap 'rm -f "$LOG"' EXIT
codex "${args[@]}" </dev/null >"$LOG" 2>&1 || { tail -5 "$LOG" >&2; die "codex exec failed"; }

# Fallback: if Codex generated but did not copy, take the newest image of this thread.
if [[ ! -s $OUT ]]; then
  thread=$(grep -o '"thread_id":"[^"]*"' "$LOG" | head -1 | cut -d'"' -f4)
  dir="${CODEX_HOME:-$HOME/.codex}/generated_images/$thread"
  src=$([[ -n $thread && -d $dir ]] && ls -t "$dir"/* 2>/dev/null | head -1 || true)
  [[ -n $src ]] || { grep -o '"text":"[^"]*"' "$LOG" | tail -1 >&2; die "no image was generated"; }
  cp "$src" "$OUT"
fi
echo "$OUT ($(file -b "$OUT" | cut -d, -f1-2))"
