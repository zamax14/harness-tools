---
description: Git/GitHub shortcuts - branches, rule-checked commits, create/update PRs, stacked PRs, issues, labels, milestones, tags, releases and repos with one command that only needs the text. Use for any GitHub task instead of composing raw gh/git calls.
argument-hint: "[what to do on GitHub]"
---

Pass only the text; `S="${CLAUDE_SKILL_DIR}/gh.sh"`. Defaults: base `develop` else default
branch, PRs ready, repos private. Every PR command prints `url head -> base | title | body: N chars`;
trust that line, do not re-read or re-edit the PR. Body `-` = stdin (heredoc). Chain calls with `&&`.

User instructions (may be empty): $ARGUMENTS

```bash
bash "$S" branch <type/name>                                   # from the base branch
bash "$S" commit "<type(scope): description>" [paths...]       # one atomic change; enforces the commit rules
bash "$S" pr "<title>" ["<body>"] [--branch B] [--base B] [--draft]   # create, or update the open PR
bash "$S" stack <b1> "<title>" "<body>" <b2> "<title>" "<body>" ...   # bottom to top; init + submit + titles in one call
bash "$S" merge [stack-or-pr-number] [--squash|--rebase|--merge]   # atomic merge of the whole stack (or up to that PR), then sync
bash "$S" issue "<title>" ["<body>"] [--label a,b] [--milestone M] [--assignee @me]   # creates missing labels/milestone
bash "$S" label "<name>" [color] ["<description>"]
bash "$S" milestone "<title>" [YYYY-MM-DD] ["<description>"]
bash "$S" tag <tag> ["<message>"]                              # annotated + pushed
bash "$S" release <tag> ["<notes>"] [--title T]                # no notes -> generated
bash "$S" repo <name> ["<description>"] [--public]             # current dir; pushes if it has commits
```

- `commit` refuses `main`/`master`/`develop`; pass `--allow-protected` only when the user authorized it.
- Branches built on another unmerged branch go through `stack`, never `pr --base <branch>`.
  Give every branch its title and body in that one call, e.g.
  `stack feat/a "feat(a): add a" "Closes #1" feat/b "feat(b): add b" "Builds on a"`; no follow-up `pr` calls.
- Merge stacks as a block with `merge`, only when the user asked to merge.
- On failure, report the error instead of retrying with raw `gh`.
