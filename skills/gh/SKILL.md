---
description: Git/GitHub shortcuts - branches, rule-checked commits, create/update PRs, stacked PRs, issues, labels, milestones, tags, releases and repos with one command that only needs the text. Use for any GitHub task instead of composing raw gh/git calls.
argument-hint: "[what to do on GitHub]"
---

Run GitHub tasks through the bundled script; pass only the text, it handles pushing, base
branch (`develop` if it exists, else the default branch), flags and defaults
(PRs ready for review, repos private). It prints the resulting URL.

User instructions (may be empty): $ARGUMENTS

```bash
S="${CLAUDE_SKILL_DIR}/gh.sh"
bash "$S" branch <type/name>                                         # new branch from develop/default branch
bash "$S" commit "<type(scope): description>" [paths...]             # stages paths (or uses what is staged), enforces the commit rules
bash "$S" pr "<title>" ["<body>"] [--base B] [--branch B] [--draft]   # create, or edit if the branch already has an open PR
bash "$S" stack <bottom-branch> ... <top-branch>                     # gh stack init (if needed) + submit; then set each title with: pr "<title>" "<body>" --branch B
bash "$S" issue "<title>" ["<body>"] [--label a,b] [--milestone M] [--assignee @me]   # missing labels/milestone are created
bash "$S" label "<name>" [color] ["<description>"]                   # create or update
bash "$S" milestone "<title>" [YYYY-MM-DD] ["<description>"]
bash "$S" tag <tag> ["<message>"]                                    # annotated tag on HEAD + push
bash "$S" release <tag> ["<notes>"] [--title T]                      # no notes -> generated notes
bash "$S" repo <name> ["<description>"] [--public]                   # from the current dir; pushes if there are commits
```

- Long bodies: pass `-` as the body and feed it through a heredoc (`<<'EOF' ... EOF`).
- `commit` enforces `~/.claude/rules/git-commits.md` (single-line conventional message, no
  co-authors, refuses protected branches unless `--allow-protected` because the user authorized it).
  One logical change per call: group the diff into atomic commits and pass each one its paths.
  PR titles follow the same `type(scope): description` format.
- Branches that build on another unmerged branch always go through `stack`, never `pr --base <branch>`.
- If a command fails, report its error; do not retry with raw `gh` flags that bypass the defaults.
