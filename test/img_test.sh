#!/usr/bin/env bash
# Self-check for skills/img/img.sh with a stub codex. Run: test/img_test.sh
set -euo pipefail
IMG="$(cd "$(dirname "$0")/.." && pwd)/skills/img/img.sh"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/codex/generated_images/t1"
printf 'PNGDATA' >"$TMP/codex/generated_images/t1/gen.png"
cat >"$TMP/bin/codex" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$@" >"$CODEX_ARGS"
echo '{"type":"thread.started","thread_id":"t1"}'   # never copies: exercises the fallback
STUB
chmod +x "$TMP/bin/codex"
export PATH="$TMP/bin:$PATH" CODEX_HOME="$TMP/codex" CODEX_ARGS="$TMP/args"
pass=0; ok() { if eval "$2"; then pass=$((pass + 1)); else echo "FAIL: $1"; cat "$TMP/args"; exit 1; fi; }

out=$("$IMG" "a red cube" "$TMP/out/cube" --aspect square --transparent)
ok "fallback copies thread image, adds .png" '[[ -f $TMP/out/cube.png && $out == $TMP/out/cube.png* ]]'
ok "prompt is the first exec argument" '[[ $(sed -n 2p $TMP/args) == *"Generate: a red cube"*"Aspect: square"*"Transparent"* ]]'
"$IMG" "make it blue" "$TMP/out/cube.png" --edit "$TMP/out/cube.png" >/dev/null
ok "no overwrite, versioned" '[[ -f $TMP/out/cube-v2.png ]]'
ok "edit attaches the image" 'grep -qx -- -i $TMP/args && grep -q "Edit the attached image" $TMP/args'
ok "missing image rejected" '! "$IMG" x "$TMP/y.png" --ref "$TMP/nope.png" 2>/dev/null'
ok "bad aspect rejected" '! "$IMG" x "$TMP/y.png" --aspect wide 2>/dev/null'
echo "ok: $pass checks passed"
