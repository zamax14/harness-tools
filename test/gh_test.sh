#!/usr/bin/env bash
# Self-check for skills/gh/gh.sh with a stub gh that logs its calls. Run: test/gh_test.sh
set -euo pipefail
GHSH="$(cd "$(dirname "$0")/.." && pwd)/skills/gh/gh.sh"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
LOG="$TMP/gh.log"; mkdir "$TMP/bin"
cat >"$TMP/bin/gh" <<'STUB'
#!/usr/bin/env bash
echo "$*" >>"$GH_LOG"
case "$*" in
  "pr list --head edited"*)  echo https://x/pr/1 ;;
  "pr list --head feat/y"*)  echo https://x/pr/7 ;;
  "label list"*)             echo bug ;;
  "api --paginate"*)         echo v1 ;;
  "repo view"*)              echo main ;;
  "stack view"*)             exit 1 ;;
esac
STUB
chmod +x "$TMP/bin/gh"
export PATH="$TMP/bin:$PATH" GH_LOG="$LOG" GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
git init -q --bare "$TMP/remote.git"
git init -q -b main "$TMP/proj"; cd "$TMP/proj"
git remote add origin "$TMP/remote.git"; git commit -q --allow-empty -m init
pass=0; check() { if grep -qF -- "$2" "$LOG"; then pass=$((pass + 1)); else echo "FAIL: $1"; cat "$LOG"; exit 1; fi; }

fails() { if "$GHSH" "$@" >/dev/null 2>&1; then echo "FAIL: should fail: $*"; exit 1; else pass=$((pass + 1)); fi; }
echo a >a.txt
fails commit "feat(a): add a" a.txt                     # protected branch
"$GHSH" branch feat/x >/dev/null
[[ $(git branch --show-current) == feat/x ]] && pass=$((pass + 1))
fails branch "Bad Name"
fails commit "added a" a.txt                            # not conventional
fails commit $'feat(a): add a\n\nbody' a.txt            # multi-line
fails commit "feat(a): add a"                           # nothing staged
"$GHSH" commit "feat(a): add a" a.txt >/dev/null
[[ $(git log -1 --format=%B) == "feat(a): add a" ]] && pass=$((pass + 1))
"$GHSH" pr "feat(x): add x" "body" >/dev/null
check "pr create against default branch" "pr create --head feat/x --base main --title feat(x): add x --body body"
git ls-remote -q --exit-code --heads origin feat/x >/dev/null && pass=$((pass + 1))

git branch -q develop
"$GHSH" pr "t" --draft >/dev/null
check "develop preferred, draft flag" "--base develop --title t --body  --draft"

"$GHSH" pr "new title" --branch edited >/dev/null
check "existing pr is edited via REST" "api -X PATCH repos/{owner}/{repo}/pulls/1 -f title=new title"

echo "from stdin" | "$GHSH" issue "bug(y): z" - --label bug,ui --milestone v2 >/dev/null
check "missing label created" "label create ui"
check "missing milestone created" "milestone"
check "issue body from stdin" "issue create --title bug(y): z --body from stdin --label bug,ui --milestone v2"
! grep -q "label create bug" "$LOG" && pass=$((pass + 1))

"$GHSH" milestone "v3" 2026-12-31 >/dev/null
check "milestone due date" "due_on=2026-12-31T00:00:00Z"

"$GHSH" tag v0.1.0 >/dev/null
git ls-remote -q --exit-code --tags origin v0.1.0 >/dev/null && pass=$((pass + 1))
"$GHSH" release v0.1.0 >/dev/null
check "release from existing tag" "release create v0.1.0 --title v0.1.0 --generate-notes"

git branch -q feat/y
out=$("$GHSH" stack feat/x "feat(x): t" "body x" feat/y "feat(y): t2")
check "stack init with branches only" "stack init feat/x feat/y"
check "stack submit" "stack submit --auto --open"
check "stack titles applied" "api -X PATCH repos/{owner}/{repo}/pulls/7 -f title=feat(y): t2 -q"
grep -q "feat/x: no open PR" <<<"$out" && pass=$((pass + 1))
fails stack "not-a-branch" "t"
fails merge                                             # not in a stack, no number
"$GHSH" merge 5 --squash >/dev/null
check "stack merge whole block" "stack merge 5 --yes --merge-method squash"
check "stack synced after merge" "stack sync"

"$GHSH" repo demo "a demo" >/dev/null
check "repo private and pushed" "repo create demo --source . --remote origin --private --description a demo --push"

echo "ok: $pass checks passed"
