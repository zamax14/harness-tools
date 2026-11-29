---
description: Status table of running subagents, background tasks and remote jobs from this conversation
disable-model-invocation: true
---

Report the progress of everything running on behalf of this conversation.

1. From this conversation's context, identify everything launched: subagents, background shells, workflows, scheduled/loop tasks, and any work sent outside this machine (ssh servers, Slurm, pueue, docker, CI runs, cloud jobs, APIs). Infer where things run from the conversation; do not ask the user.
2. Check each one live where possible (task tools, `squeue`, `pueue status`, `docker ps`, `gh run list`, logs over ssh, etc.). Read-only: never stop, restart or modify anything.
3. Reply using the output below.

## Output
Reply in the user's language. Omit a section with nothing to report. No text outside this template.
Status is one of `✅ terminado`, `⏳ corriendo`, `⏸ esperando`, `❌ falló`; ETA is `~N min` or `—`.
```
| qué | dónde | estado | progreso / ETA | notas |
|---|---|---|---|---|
| <task> | <local / host / CI> | <status> | <N/M, ~N min> | <one short note> |
**Bloqueos**: <...>
**Te espera**: <decisions or actions the user owes>
**¿Seguro pausar?**: <sí / no, porque ...>
```
If nothing is running: one line saying so, then `**Hecho** / **Pendiente** / **Siguiente**` one line each.
