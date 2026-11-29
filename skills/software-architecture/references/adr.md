# Architecture Decision Records (ADRs)

An ADR captures one architecturally significant decision: its context, the options, the choice, and the
consequences. Michael Nygard introduced the format in 2011; MADR (Markdown Architectural Decision
Records, current major version 4.0.0, 2024) is the most used structured template.

## When to write one

Write an ADR when a decision:
- is costly to reverse (database, framework, service split, public API style, auth, data model);
- will surprise a newcomer ("why don't we use an ORM here?");
- was debated (more than one reasonable option existed);
- deviates from a skill/team default (e.g. "we use microservices for X because ...").

Do not write ADRs for: reversible local choices (a helper library inside one module), style rules
(those go in linters/config), or decisions with no alternatives.

## Where and how

- Location: `docs/decisions/` (MADR convention; `docs/adr/` is also common - pick one per repo).
- File name: `NNNN-title-with-dashes.md`, numbered sequentially, lowercase (`0007-use-postgres-queue.md`).
- One decision per file. Keep it to about one page.
- Status lifecycle: `proposed` -> `accepted` | `rejected`; later `deprecated` or
  `superseded by [ADR-0012](0012-....md)`. Never delete or rewrite an accepted ADR's decision; write a
  new one that supersedes it and link both ways.
- Commit the ADR in the same PR as the change it justifies (or a PR before it, as `proposed`, for review).
- First ADR of a repo: `0001-record-architecture-decisions.md`.
- Tooling (optional): `adr-tools` (`adr new "Use Postgres queue"`), Log4brains for a static site. A
  template file and `cp` are enough.

## Template (MADR 4 minimal, adapted)

The ready-to-copy file is `${CLAUDE_SKILL_DIR}/examples/adr-template.md`. Sections:

1. Title (H1): short, states problem and solution ("Use a Postgres-backed job queue").
2. Front matter: `status`, `date`, `decision-makers` (optional `consulted`, `informed`).
3. Context and Problem Statement: 2-5 sentences; the forces at play; link issues.
4. Decision Drivers (optional): the criteria that matter (cost, latency, team skill, ops burden).
5. Considered Options: list, including "do nothing" when realistic.
6. Decision Outcome: "Chosen option: X, because ..." tied to the drivers.
   - Consequences: Good / Bad / Neutral, concrete.
   - Confirmation: how compliance is checked (import contract, test, review item, benchmark).
7. Pros and Cons of the Options (optional): per option, Good/Bad bullets.
8. More Information (optional): links, revisit trigger ("revisit if jobs > 1k/s").

## Writing rules

- Write the context so someone in two years understands it without you: numbers, constraints, dates.
- State the decision in active voice: "We will use X." not "X could be considered".
- Name the downsides you accept. An ADR with only pros is a sales pitch.
- Include a revisit trigger when the decision depends on scale or a temporary constraint.
- Keep code examples and long analyses out; link to a spike branch or doc instead.

## Example

```markdown
---
status: accepted
date: 2026-03-14
decision-makers: platform team
---

# Use a Postgres-backed job queue instead of Redis + Celery

## Context and Problem Statement

The API needs background jobs (emails, PDF generation, ~2k jobs/day, peak 20/min). We run Postgres 17
already and no Redis. Jobs must be enqueued atomically with the data change that triggers them; today
two incidents lost emails when the API crashed between commit and enqueue.

## Decision Drivers

- Atomic enqueue with business data
- No new infrastructure to operate (team of 3)
- Python async support

## Considered Options

- Celery + Redis
- procrastinate (Postgres, LISTEN/NOTIFY)
- arq + Redis

## Decision Outcome

Chosen option: procrastinate, because it enqueues in the same transaction as the data change and adds
no infrastructure.

### Consequences

- Good: lost-job incidents eliminated by construction; one less service to run and back up.
- Bad: queue load lands on the primary database; throughput ceiling far below Redis.
- Neutral: workers run as a separate process type (`procrastinate worker`).

### Confirmation

Integration test enqueues inside a rolled-back transaction and asserts no job exists.

## More Information

Revisit if sustained throughput exceeds ~100 jobs/s or the DB CPU from queue queries exceeds 10%.
```

## Reviewing an ADR

- [ ] The problem is stated independently of the solution
- [ ] At least two real options considered
- [ ] The choice is justified against stated drivers
- [ ] Negative consequences are listed
- [ ] Confirmation / enforcement is concrete
- [ ] Status and date set; supersession links in both directions

Sources:
- https://adr.github.io/
- https://adr.github.io/madr/
- https://github.com/adr/madr
- https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions
- https://github.com/npryce/adr-tools
- https://github.com/thomvaill/log4brains
