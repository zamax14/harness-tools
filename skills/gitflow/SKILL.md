---
description: Commit all pending work in atomic commits and integrate it into develop (or main/master)
argument-hint: "[free-form instructions, e.g. 'to staging', 'only the api changes']"
disable-model-invocation: true
---

Integrate the pending work of this repo.

User instructions (may be empty): $ARGUMENTS

Current state:
!`git status --short 2>&1 || true`
!`git branch --show-current 2>&1 || true`
!`git branch -a --format='%(refname:short)' 2>&1 | head -40 || true`

## Rules
- Instructions above override every default below (target branch, scope, PR vs merge, etc.).
- Default target branch: `develop` if it exists locally or on the remote, else `main`, else `master`.
- Follow `~/.claude/rules/git-commits.md` for every commit (single-line conventional messages, atomic commits, no co-authors).
- Invoking this command authorizes committing and pushing to the target branch for this run only.
- Never force-push. Never rewrite published history.
- Do not commit secrets (.env, credentials, keys); if any are pending, stop and tell the user.

## Steps
Use `${CLAUDE_SKILL_DIR}/../gh/gh.sh` (the `gh` skill) when it exists; otherwise plain git/gh.

1. Review the full diff and group changes into atomic logical commits; create each with `gh.sh commit "<message>" <paths...>` (add `--allow-protected` when committing on the target branch, which this command authorizes).
2. If on a feature branch: commit there, push it, then merge into the target (`--no-ff`) and push the target. If the remote rejects a direct push (protected branch), open a PR with `gh.sh pr "<title>" "<body>" --base <target>` instead.
3. If the work spans several dependent branches, or the branch already belongs to a stack (`gh stack view` succeeds): publish them with `gh.sh stack` (titles and bodies inline) and integrate the whole block with `gh.sh merge` instead of merging locally.
4. If already on the target branch: commit there and push.
5. If the merge conflicts, resolve only trivial conflicts; otherwise stop and report.
6. Reply using the output below.

## Output
Reply in the user's language. Omit a section with nothing to report. No text outside this template.
```
**Integrado en** `<target>` · <merge local | PR | stack>
| sha | commit |
|---|---|
| <short-sha> | <type(scope): description> |
**PR / stack**: <url per PR>
**Pendiente**: <conflicts, rejected push, secrets found>
```
