#!/usr/bin/env python3
"""Count non-empty lines per file (template for a stdlib-only Unix-style CLI).

Reads FILEs or stdin ("-" or no args). Results to stdout, diagnostics to stderr.
Exit codes: 0 ok, 1 some input failed, 2 usage error, 130 interrupted.

Run the self-check: python3 cli_template.py --self-test
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

__version__ = "0.1.0"
log = logging.getLogger("count")


class CliError(Exception):
    """Expected failure: printed as one line, exit 1."""


@dataclass(frozen=True, slots=True)
class Count:
    file: str
    lines: int


# --- functional core: no I/O, no printing ---------------------------------------------
def count_nonempty(lines: Iterable[str]) -> int:
    return sum(1 for line in lines if line.strip())


# --- imperative shell ---------------------------------------------------------------
def count_file(path: str) -> Count:
    if path == "-":
        return Count("-", count_nonempty(sys.stdin))
    try:
        with open(path, encoding="utf-8") as f:
            return Count(path, count_nonempty(f))
    except OSError as e:
        raise CliError(f"{path}: {e.strerror}") from e
    except UnicodeDecodeError as e:
        raise CliError(f"{path}: not UTF-8 text ({e.reason})") from e


def render(counts: Sequence[Count], as_json: bool) -> str:
    if as_json:
        return json.dumps([asdict(c) for c in counts], ensure_ascii=False)
    return "\n".join(f"{c.lines}\t{c.file}" for c in counts)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="count",
        description="Count non-empty lines in each FILE.",
        epilog="example: count data/*.csv --json | jq '.[].lines'",
    )
    p.add_argument("files", nargs="*", default=["-"], metavar="FILE", help="input files ('-' = stdin)")
    p.add_argument("--json", action="store_true", help="machine-readable JSON output")
    p.add_argument("-v", "--verbose", action="count", default=0, help="more logging on stderr")
    p.add_argument("--debug", action="store_true", help="show tracebacks")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)  # exits 2 on usage errors
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.DEBUG if args.verbose > 1 else logging.INFO if args.verbose else logging.WARNING,
        format="%(name)s: %(message)s",
    )
    counts: list[Count] = []
    failed = 0
    try:
        for path in args.files:
            log.info("reading %s", path)
            try:
                counts.append(count_file(path))
            except CliError as e:
                print(f"count: {e}", file=sys.stderr)
                failed += 1
        if counts:
            print(render(counts, args.json))
    except KeyboardInterrupt:
        print("count: interrupted", file=sys.stderr)
        return 130
    except BrokenPipeError:
        # Reader closed the pipe (e.g. `| head`): silence the flush error at exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1
    except Exception as e:  # unexpected: short message unless --debug
        if args.debug:
            raise
        print(f"count: unexpected error: {e} (rerun with --debug)", file=sys.stderr)
        return 1
    return 1 if failed else 0


def _self_test() -> None:
    assert count_nonempty(["a\n", "\n", "  \n", "b"]) == 2
    assert render([Count("x", 3)], as_json=False) == "3\tx"
    assert json.loads(render([Count("x", 3)], as_json=True)) == [{"file": "x", "lines": 3}]
    assert main(["/definitely/missing"]) == 1
    print("self-test ok", file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        _self_test()
        sys.exit(0)
    sys.exit(main())
