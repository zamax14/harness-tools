---
description: Explore the current repo and summarize what it is, how it is built and its state
argument-hint: "[focus, e.g. 'the ETL' or 'auth']"
disable-model-invocation: true
context: fork
agent: Explore
---

Explore this repository and explain it to someone who is about to work on it.

Focus (may be empty): $ARGUMENTS

Read README, CLAUDE.md/AGENTS.md, docs, manifests (package.json, pyproject, Cargo.toml, compose files, CI), entry points and the directory structure. Skim code only as needed.

If a focus was given, go deeper on it and keep the rest brief.

## Output
Reply in the user's language, in the chat. Omit a section with nothing to report. No text outside this template.
At most 5 bullets per section; cite every claim about code as `path:line`.
```
**Propósito**: <what it does and for whom, 2-3 lines>
**Stack y arquitectura**
- <piece> → <how it connects> (`path:line`)
**Estructura**
| dir | para qué |
|---|---|
| `<dir>/` | <one line> |
**Cómo se corre**: `<dev>` · `<test>` · `<deploy>`
**Estado**: <maturity, gaps, TODOs, deprecated parts>
**Archivos para empezar**: `<path>`, `<path>`, `<path>`
```
