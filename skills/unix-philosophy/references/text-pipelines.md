# Text pipelines: idioms that are correct on real data

Default locale matters: `sort`, `uniq`, `[a-z]` ranges and `\w` depend on `LC_ALL`/`LC_COLLATE`. For
byte-wise, reproducible results set `LC_ALL=C` (also much faster). For human-language sorting of UTF-8
text, keep a UTF-8 locale explicitly (`LC_ALL=C.UTF-8` collates by code point).

## Counting and ranking

```bash
# Top 10 most frequent values in column 3 of a TSV
cut -f3 data.tsv | sort | uniq -c | sort -rn | head -n 10

# Same, in one awk pass (no big sort of all rows)
awk -F'\t' '{c[$3]++} END {for (k in c) print c[k] "\t" k}' data.tsv | sort -rn | head -n 10

# Distinct count
cut -f3 data.tsv | sort -u | wc -l
```

`uniq` only collapses *adjacent* duplicates - always `sort` first (or use `awk '!seen[$0]++'` to dedupe
while keeping first-seen order).

## grep

- Use `grep -F` for fixed strings (no regex surprises, faster), `-E` for extended regex, `-P` only if
  GNU grep with PCRE is guaranteed.
- `-r`/`-R` recursive, `-l` filenames only, `-c` counts, `-m N` stop after N matches, `-q` quiet for tests,
  `-x` whole line, `-w` whole word, `-i` case-insensitive, `--` before the pattern if it may start with `-`.
- Exit codes: 0 match, 1 no match, 2 error. Under `set -e`/pipefail, no-match is a failure.
- In code repos prefer `rg` (ripgrep): respects `.gitignore`, faster, `--json` output, `-0` NUL paths.
- `git grep` searches tracked files only and is fast.

## sed

- Portable: no `-i` (GNU `sed -i` vs BSD `sed -i ''`). In-place portable: `perl -pi -e 's/a/b/g' file`
  or `sed 's/a/b/g' f > f.tmp && mv f.tmp f`.
- Use a delimiter other than `/` for paths: `sed 's|/usr/local|/opt|g'`.
- `sed -n '10,20p'` print a range; `sed '/^#/d'` delete comment lines; `sed -E` for ERE.
- Anything beyond one-line substitutions: use awk or Python.

## awk

```bash
awk -F, 'NR > 1 { sum += $4 } END { printf "%.2f\n", sum }' sales.csv   # sum a column, skip header
awk -F'\t' -v OFS='\t' '$2 >= 100 { print $1, $2 }' in.tsv               # filter + project
awk 'length > 120 { print FILENAME ":" FNR }' *.py                       # long lines
```

awk splits on the field separator literally - it does NOT understand quoted CSV (`"a,b",c`). For real
CSV use a CSV-aware tool: `python -c` with the `csv` module, `duckdb`, `mlr` (Miller), `xsv`/`qsv`.

## CSV / Parquet at the command line: DuckDB

DuckDB reads CSV/Parquet/JSON directly and is the right tool once you need joins, group-bys or types:

```bash
duckdb -c "SELECT city, count(*) n FROM 'people.csv' GROUP BY city ORDER BY n DESC LIMIT 10"
duckdb -c "COPY (SELECT * FROM read_csv('raw/*.csv')) TO 'all.parquet' (FORMAT parquet)"
duckdb -json -c "SELECT * FROM 'data.parquet' LIMIT 5" | jq .
```

## jq

```bash
jq -r '.items[] | [.id, .name] | @tsv' resp.json        # JSON -> TSV
jq -c '.[]' array.json                                  # array -> JSON Lines
jq -s '.' records.jsonl                                 # JSON Lines -> array (slurp)
jq --arg name "$name" '.users[] | select(.name == $name)' users.json   # pass shell vars safely
jq -e '.ok' resp.json >/dev/null                        # exit 1 if false/null: use in `if`
jq '.version = $v' --arg v "$v" pkg.json > pkg.tmp && mv pkg.tmp pkg.json
gh pr list --json number,title --jq '.[] | "\(.number)\t\(.title)"'
```

Never build JSON with string concatenation in bash (`"{\"name\": \"$name\"}"` breaks on quotes).
Use `jq -n --arg name "$name" '{name: $name}'`.

## NUL-safe pipelines (filenames with spaces/newlines)

```bash
find . -type f -name '*.tmp' -print0 | xargs -0 rm --
git ls-files -z '*.py' | xargs -0 ruff check
rg -l0 TODO | xargs -0 sed -n '1p'
```

`xargs` without `-0` splits on whitespace and interprets quotes - unsafe for filenames. Add
`--no-run-if-empty` (GNU; `-r`) so nothing runs on empty input. Parallelize with `xargs -0 -P "$(nproc)" -n 1`.

## Joining and comparing

```bash
comm -12 <(sort a.txt) <(sort b.txt)      # lines in both
comm -23 <(sort a.txt) <(sort b.txt)      # only in a
join -t $'\t' <(sort -k1,1 a.tsv) <(sort -k1,1 b.tsv)   # join on first column
diff <(jq -S . a.json) <(jq -S . b.json)  # semantic JSON diff (sorted keys)
```

## Sorting

- `sort -k2,2n` numeric by second field only (the `,2` matters: `-k2` sorts from field 2 to end of line).
- `sort -t $'\t'` set separator; `-u` unique; `-h` human sizes (`du -sh * | sort -h`); `-V` version sort.
- `sort -S 50% --parallel="$(nproc)"` for big files.

## Streaming and performance

- Prefer tools that stream (grep, awk, sed, jq without `-s`) over ones that load everything.
- Filter early in the pipeline (`grep` before `sort`).
- `LC_ALL=C grep` is often several times faster on ASCII data.
- Use `pv` to watch throughput on long pipelines.
- `tee` to save an intermediate stage: `cmd | tee raw.log | grep ERROR`.
- `set -o pipefail` in scripts so a failing early stage is not hidden.

## When to leave the shell

Use Python/polars/DuckDB when: quoted CSV, joins on several keys, date arithmetic, nested JSON
transformation beyond a few jq filters, or the pipeline must be tested and maintained.

Sources:
- https://www.gnu.org/software/coreutils/manual/coreutils.html
- https://www.gnu.org/software/gawk/manual/gawk.html
- https://www.gnu.org/software/grep/manual/grep.html
- https://jqlang.org/manual/
- https://duckdb.org/docs/stable/data/csv/overview
- https://github.com/BurntSushi/ripgrep
- https://miller.readthedocs.io/
