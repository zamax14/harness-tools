# Unix principles

## McIlroy (1978, Bell System Technical Journal foreword)

1. Make each program do one thing well. To do a new job, build afresh rather than complicate old
   programs by adding new "features".
2. Expect the output of every program to become the input to another, as yet unknown, program. Don't
   clutter output with extraneous information. Avoid stringently columnar or binary input formats.
   Don't insist on interactive input.
3. Design and build software, even operating systems, to be tried early, ideally within weeks. Don't
   hesitate to throw away the clumsy parts and rebuild them.
4. Use tools in preference to unskilled help to lighten a programming task, even if you have to detour
   to build the tools and expect to throw some of them out after you've finished using them.

Later summary (quoted by Peter Salus, A Quarter Century of Unix, 1994): "Write programs that do one
thing and do it well. Write programs to work together. Write programs to handle text streams, because
that is a universal interface."

## Raymond's 17 rules (The Art of Unix Programming, 2003) - with what they mean today

| # | Rule | Apply it as |
|---|---|---|
| 1 | Modularity: write simple parts connected by clean interfaces | Small functions/modules/tools with narrow contracts |
| 2 | Clarity: clarity is better than cleverness | Boring code; name things; no tricks to save lines |
| 3 | Composition: design programs to be connected to other programs | stdin/stdout, `--json`, exit codes, no forced interactivity |
| 4 | Separation: separate policy from mechanism; interfaces from engines | Engine library + thin CLI/HTTP frontends; config decides policy |
| 5 | Simplicity: design for simplicity; add complexity only where you must | YAGNI; justify every option |
| 6 | Parsimony: write a big program only when it is clear by demonstration that nothing else will do | Try a pipeline/existing tool first |
| 7 | Transparency: design for visibility to make inspection and debugging easier | `--verbose`, `--dry-run`, readable logs, plain-text state |
| 8 | Robustness: robustness is the child of transparency and simplicity | Simple code fails in obvious ways |
| 9 | Representation: fold knowledge into data so program logic can be stupid and robust | Tables/dicts/config over branching code |
| 10 | Least Surprise: in interface design, always do the least surprising thing | Standard flags (`-h`, `-o`, `-n`), conventional behavior |
| 11 | Silence: when a program has nothing surprising to say, it should say nothing | No banners, no "Done!" on success unless TTY and useful |
| 12 | Repair: when you must fail, fail noisily and as soon as possible | Non-zero exit, message on stderr, at the earliest point |
| 13 | Economy: programmer time is expensive; conserve it in preference to machine time | High-level language first; optimize after measuring |
| 14 | Generation: avoid hand-hacking; write programs to write programs when you can | Codegen from schemas (OpenAPI -> client, Prisma, protobuf) |
| 15 | Optimization: prototype before polishing. Get it working before you optimize it | Make it work, make it right, make it fast |
| 16 | Diversity: distrust all claims for "one true way" | Pick tools per problem; avoid dogma |
| 17 | Extensibility: design for the future, because it will be here sooner than you think | Versioned formats, ignore unknown fields, leave room in protocols - not speculative features |

Note the tension between 5 and 17: extensibility means *formats and protocols* that tolerate growth
(versioned JSON, unknown-field tolerance), not speculative code paths.

## Rob Pike's 5 rules of programming (Notes on C Programming, 1989)

1. You can't tell where a program is going to spend its time. Don't put in a speed hack until you've
   proven that's where the bottleneck is.
2. Measure. Don't tune for speed until you've measured.
3. Fancy algorithms are slow when n is small, and n is usually small.
4. Fancy algorithms are buggier than simple ones. Use simple algorithms and simple data structures.
5. Data dominates. If you've chosen the right data structures, the algorithms will almost always be
   self-evident.

## Gancarz (The UNIX Philosophy, 1994) - nine tenets

Small is beautiful; make each program do one thing well; build a prototype as soon as possible; choose
portability over efficiency; store data in flat text files; use software leverage; use shell scripts to
increase leverage and portability; avoid captive user interfaces; make every program a filter.

## What a good filter looks like

- Reads from files given as arguments, or stdin when none (or when the argument is `-`).
- Writes results to stdout, one record per line (or JSON Lines for structured records).
- Writes nothing else to stdout. Diagnostics to stderr.
- Streams: processes input incrementally, so it works on 10 GB and in `tail -f | tool`.
- Exits non-zero on failure; exits cleanly on SIGPIPE when the reader closes early (`tool | head`).

```python
#!/usr/bin/env python3
"""Uppercase the 'name' field of JSON Lines records. Reads files or stdin."""
import fileinput
import json
import signal
import sys

signal.signal(signal.SIGPIPE, signal.SIG_DFL)   # die quietly when piped into `head`

def main() -> int:
    bad = 0
    for lineno, line in enumerate(fileinput.input(encoding="utf-8"), 1):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as e:
            print(f"{fileinput.filename()}:{lineno}: invalid JSON: {e}", file=sys.stderr)
            bad += 1
            continue
        rec["name"] = str(rec.get("name", "")).upper()
        sys.stdout.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main())
```

`fileinput.input()` gives files-or-stdin semantics (including `-`) for free.

## Text streams in 2026

Text is still the universal interface, but prefer *structured* text when records have fields:
- JSON Lines (one JSON object per line) for records - streams, greps, and `jq -c` friendly.
- CSV/TSV for tabular data; TSV avoids quoting hell when fields have no tabs.
- Never parse human-formatted output (`ls -l`, aligned tables) in scripts; ask the tool for
  `--json`/`--porcelain`/`-0` (`git status --porcelain=v2 -z`, `docker ps --format json`,
  `gh pr list --json number,title`, `kubectl -o json`).

## Separation of mechanism and policy - example

Mechanism: a library function `sync(src, dst, *, delete=False, dry_run=False)`.
Policy: the CLI flags, a config file, or a cron entry choose `delete=True`.
This lets the same engine serve a CLI, a FastAPI endpoint and a test without edits.

## Anti-patterns

- A CLI that prints a banner or ANSI color into a pipe.
- "Interactive only" tools that cannot be scripted.
- Exit code 0 after an error message.
- Tools that silently do nothing on bad input.
- Binary or proprietary state files when a text file would do.
- Rewriting `sort | uniq -c | sort -rn` in 80 lines of Python for a one-off.

Sources:
- https://en.wikipedia.org/wiki/Unix_philosophy
- http://www.catb.org/~esr/writings/taoup/html/ch01s06.html
- http://doc.cat-v.org/bell_labs/pikestyle
- https://docs.python.org/3/library/fileinput.html
- https://jsonlines.org/
- https://git-scm.com/docs/git-status#_porcelain_format_version_2
