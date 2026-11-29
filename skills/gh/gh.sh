#!/usr/bin/env bash
# One-shot GitHub shortcuts: pass the text, the script picks flags, base branch and defaults.
# Usage: gh.sh <branch|commit|pr|stack|merge|issue|label|milestone|tag|release|repo> args...   (see SKILL.md)
# A body argument of "-" is read from stdin.
set -euo pipefail

die() { echo "gh.sh: $*" >&2; exit 1; }
usage() { sed -n '2,4p' "$0" | cut -c3-; exit "${1:-0}"; }

# ---------- args: positionals in P, flags in vars ----------
P=() BASE="" BRANCH="" LABELS="" MILESTONE="" ASSIGNEE="" TITLE="" DRAFT=0 PUBLIC=0 PROTECTED=0 METHOD=""
CMD=${1:-}; [[ -n $CMD ]] || usage 1; shift
[[ $CMD =~ ^(-h|--help|help)$ ]] && usage
while [[ $# -gt 0 ]]; do
  case $1 in
    --base)      BASE=${2:?--base needs a value}; shift ;;
    --branch)    BRANCH=${2:?--branch needs a value}; shift ;;
    --label)     LABELS=${2:?--label needs a value}; shift ;;
    --milestone) MILESTONE=${2:?--milestone needs a value}; shift ;;
    --assignee)  ASSIGNEE=${2:?--assignee needs a value}; shift ;;
    --title)     TITLE=${2:?--title needs a value}; shift ;;
    --draft)     DRAFT=1 ;;
    --public)    PUBLIC=1 ;;
    --allow-protected) PROTECTED=1 ;;
    --merge|--squash|--rebase) METHOD=${1#--} ;;
    -h|--help)   usage ;;
    --*)         die "unknown option: $1" ;;
    *)           P+=("$1") ;;
  esac
  shift
done
arg() { local v=${P[$1]:-}; [[ $v == - ]] && v=$(cat); printf '%s' "$v"; }
need() { [[ ${#P[@]} -ge $1 ]] || die "$CMD: $2"; }

in_repo() { git rev-parse --git-dir >/dev/null 2>&1 || die "not inside a git repository"; }
gh auth status >/dev/null 2>&1 || die "gh is not authenticated: run 'gh auth login'"

base_branch() { # develop if it exists, else the repo default branch (same rule as /gitflow)
  if git show-ref -q --verify refs/heads/develop || git ls-remote -q --exit-code --heads origin develop >/dev/null 2>&1; then
    echo develop
  else
    gh repo view --json defaultBranchRef -q .defaultBranchRef.name
  fi
}

ensure_labels() { # comma list -> create the ones the repo lacks
  local have l; have=$(gh label list --limit 1000 --json name -q '.[].name')
  IFS=, read -ra want <<<"$1"
  for l in "${want[@]}"; do
    grep -qxF -- "$l" <<<"$have" || gh label create "$l" >/dev/null
  done
}

# One confirmation line per PR so the caller never has to re-read it.
PR_FMT='"\(.html_url) \(.head.ref) -> \(.base.ref) | \(.title) | body: \(.body // "" | length) chars\(if .draft then " | draft" else "" end)"'
pr_url() { gh pr list --head "$1" --state open --json url -q '.[0].url'; }
show_pr() { gh api "repos/{owner}/{repo}/pulls/${1##*/}" -q "$PR_FMT"; }
edit_pr() { # url title [body]
  # ponytail: REST instead of 'gh pr edit', which breaks on the Projects (classic) GraphQL sunset
  local args=(-f title="$2"); [[ $# -ge 3 ]] && args+=(-f body="$3")
  gh api -X PATCH "repos/{owner}/{repo}/pulls/${1##*/}" "${args[@]}" -q "$PR_FMT"
}

milestone_titles() { gh api --paginate 'repos/{owner}/{repo}/milestones?state=all' -q '.[].title'; }

# ---------- commands ----------
case $CMD in
  branch)
    in_repo; need 1 'branch <type/name>'
    name=$(arg 0)
    [[ $name =~ ^[a-z]+/[a-z0-9._-]+$ ]] || die "branch must look like type/name (e.g. fix/logout-hang)"
    base=$(base_branch)
    git show-ref -q --verify "refs/heads/$base" || git fetch -q origin "$base:$base"
    git switch -q -c "$name" "$base"
    echo "branch: $name (from $base)" ;;

  commit)
    in_repo; need 1 'commit "<type(scope): description>" [paths...]'
    msg=$(arg 0)
    [[ $msg != *$'\n'* ]] || die "commit message must be a single line (split the change into more commits)"
    [[ $msg =~ ^(feat|fix|docs|chore|refactor|test|perf|build|ci|style|revert)(\([^\)]+\))?!?:\ .+ ]] \
      || die "commit message must be 'type(scope): description' (feat, fix, docs, chore, refactor, test, perf, build, ci, style, revert)"
    grep -qi 'co-authored-by' <<<"$msg" && die "no co-author trailers"
    cur=$(git branch --show-current)
    [[ $cur =~ ^(main|master|develop)$ && $PROTECTED -eq 0 ]] \
      && die "on protected branch '$cur': run 'branch type/name' first, or pass --allow-protected if the user authorized it"
    [[ ${#P[@]} -gt 1 ]] && git add -- "${P[@]:1}"
    git diff --cached --quiet && die "nothing staged: pass the paths to commit"
    git commit -q -m "$msg"
    git log -1 --format='%h %s' ;;

  pr)
    in_repo; need 1 'pr "<title>" ["<body>"] [--base B] [--branch B] [--draft]'
    title=$(arg 0) body=$(arg 1) branch=${BRANCH:-$(git branch --show-current)}
    [[ -n $branch ]] || die "detached HEAD: pass --branch"
    url=$(pr_url "$branch")
    if [[ -n $url ]]; then
      if [[ ${#P[@]} -ge 2 ]]; then edit_pr "$url" "$title" "$body"; else edit_pr "$url" "$title"; fi
    else
      git push -q -u origin "$branch"
      args=(--head "$branch" --base "${BASE:-$(base_branch)}" --title "$title" --body "$body")
      ((DRAFT)) && args+=(--draft)
      url=$(gh pr create "${args[@]}")
      if [[ -n $url ]]; then show_pr "$url"; fi
    fi ;;

  stack)
    in_repo; need 1 'stack <branch> ["<title>" ["<body>"]] <branch> ... (bottom to top)'
    branches=() titles=() bodies=()
    for a in "${P[@]}"; do # an existing local branch starts an entry, the next args are its title and body
      if git show-ref -q --verify "refs/heads/$a"; then branches+=("$a") titles+=("") bodies+=("-unset-")
      elif [[ ${#branches[@]} -eq 0 ]]; then die "stack: '$a' is not a local branch"
      elif [[ -z ${titles[-1]} ]]; then titles[-1]=$a
      elif [[ ${bodies[-1]} == -unset- ]]; then bodies[-1]=$a
      else die "stack: too many texts after branch '${branches[-1]}'"; fi
    done
    if ! gh stack view >/dev/null 2>&1; then out=$(gh stack init "${branches[@]}" 2>&1) || die "$out"; fi
    out=$(gh stack submit --auto --open 2>&1) || die "$out"
    for i in "${!branches[@]}"; do
      url=$(pr_url "${branches[$i]}"); [[ -n $url ]] || { echo "${branches[$i]}: no open PR"; continue; }
      if [[ -z ${titles[$i]} ]]; then show_pr "$url"
      elif [[ ${bodies[$i]} == -unset- ]]; then edit_pr "$url" "${titles[$i]}"
      else edit_pr "$url" "${titles[$i]}" "${bodies[$i]}"; fi
    done ;;

  merge)
    in_repo
    gh stack view >/dev/null 2>&1 || [[ ${#P[@]} -gt 0 ]] || die "merge: current branch is not in a stack (pass a stack or PR number)"
    args=(--yes); [[ -n $METHOD ]] && args+=(--merge-method "$METHOD")
    [[ ${#P[@]} -gt 0 ]] && args=("${P[0]}" "${args[@]}")
    out=$(gh stack merge "${args[@]}" 2>&1) || die "$out"
    echo "$out" | tail -5
    out=$(gh stack sync 2>&1) || echo "merged, but 'gh stack sync' failed: $out" ;;

  issue)
    in_repo; need 1 'issue "<title>" ["<body>"] [--label a,b] [--milestone M] [--assignee who]'
    args=(--title "$(arg 0)" --body "$(arg 1)")
    [[ -n $LABELS ]] && { ensure_labels "$LABELS"; args+=(--label "$LABELS"); }
    if [[ -n $MILESTONE ]]; then
      milestone_titles | grep -qxF -- "$MILESTONE" || gh api 'repos/{owner}/{repo}/milestones' -f title="$MILESTONE" >/dev/null
      args+=(--milestone "$MILESTONE")
    fi
    [[ -n $ASSIGNEE ]] && args+=(--assignee "$ASSIGNEE")
    gh issue create "${args[@]}" ;;

  label)
    in_repo; need 1 'label "<name>" [color] ["<description>"]'
    name=$(arg 0) color=$(arg 1) desc=$(arg 2) args=()
    [[ -n $color ]] && args+=(--color "${color#\#}")
    [[ -n $desc ]] && args+=(--description "$desc")
    if gh label list --limit 1000 --json name -q '.[].name' | grep -qxF -- "$name"; then
      [[ ${#args[@]} -gt 0 ]] && gh label edit "$name" "${args[@]}"
    else
      gh label create "$name" "${args[@]}"
    fi
    echo "label: $name" ;;

  milestone)
    in_repo; need 1 'milestone "<title>" [YYYY-MM-DD] ["<description>"]'
    args=(-f title="$(arg 0)")
    due=$(arg 1); [[ -z $due ]] || { [[ $due =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || die "due date must be YYYY-MM-DD"; args+=(-f due_on="${due}T00:00:00Z"); }
    desc=$(arg 2); [[ -n $desc ]] && args+=(-f description="$desc")
    gh api 'repos/{owner}/{repo}/milestones' "${args[@]}" -q .html_url ;;

  tag)
    in_repo; need 1 'tag <tag> ["<message>"]'
    tag=$(arg 0) msg=$(arg 1)
    git tag -a "$tag" -m "${msg:-$tag}"
    git push -q origin "$tag"
    echo "tag: $tag" ;;

  release)
    in_repo; need 1 'release <tag> ["<notes>"] [--title T]'
    tag=$(arg 0) notes=$(arg 1) args=()
    if git show-ref -q --verify "refs/tags/$tag"; then
      git push -q origin "$tag" # no-op when already pushed
    else
      args+=(--target "$(git branch --show-current)")
    fi
    if [[ -n $notes ]]; then args+=(--notes "$notes"); else args+=(--generate-notes); fi
    gh release create "$tag" --title "${TITLE:-$tag}" "${args[@]}" ;;

  repo)
    need 1 'repo <name> ["<description>"] [--public]'
    git rev-parse --git-dir >/dev/null 2>&1 || git init -q
    args=("$(arg 0)" --source . --remote origin)
    if ((PUBLIC)); then args+=(--public); else args+=(--private); fi
    desc=$(arg 1); [[ -n $desc ]] && args+=(--description "$desc")
    git rev-parse -q --verify HEAD >/dev/null && args+=(--push)
    gh repo create "${args[@]}" ;;

  *) die "unknown command: $CMD (branch, commit, pr, stack, merge, issue, label, milestone, tag, release, repo)" ;;
esac
