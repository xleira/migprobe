# migprobe

Apply your SQLite migrations to a copy of your database and check what they
remove.

`migprobe` copies your database, runs the migrations on the copy, and reports
what they took away: indexes, triggers and views a table rebuild left behind,
columns that vanished with rows in the table, tables dropped with data, row
counts that fell, statements SQLite rejects, and foreign keys left pointing at
nothing. It compares schema and row counts, not values.

It works on the result, not on the SQL text. Nothing is pattern-matched, so a
rebuild written by hand, by Alembic's batch mode, or by your framework is
handled the same way.

```
$ migprobe check examples/bad --db examples/app.db

migprobe 0.1.0  base: examples/app.db (copy) - 2 table(s), 8 row(s)
1 file(s), 4 statement(s) applied; after: 2 table(s), 8 row(s)

examples/bad/001_rebuild_users.sql:14  error   MS001  index idx_users_email disappeared and was not recreated
                                         hint: Recreate it after the rebuild, or drop it on purpose with DROP INDEX idx_users_email.
examples/bad/001_rebuild_users.sql:14  error   MS001  trigger users_touch disappeared and was not recreated
                                         hint: Recreate it after the rebuild, or drop it on purpose with DROP TRIGGER users_touch.
examples/bad/001_rebuild_users.sql:16  error   MS003  column users.phone was dropped while the table held 3 row(s)
                                         hint: Copy the values into a new column or table before dropping it.

3 errors, 1 note (use --verbose).
```

The same change, done correctly, passes:

```
$ migprobe check examples/good --db examples/app.db --verbose

migprobe 0.1.0  base: examples/app.db (copy) - 2 table(s), 8 row(s)
1 file(s), 8 statement(s) applied; after: 2 table(s), 8 row(s)

examples/good/001_rebuild_users.sql:17  note    MS009  table users was rebuilt and kept the same row count

1 note.
```

## Why

SQLite implements almost every `ALTER TABLE` change by rebuilding the table:
create a new table, copy the rows, drop the old one, rename. SQLite's own
documentation calls this [the twelve-step procedure][altertable] and warns that
the steps are easy to get wrong. The two usual casualties are invisible in
review:

- **Indexes and triggers are dropped with the table.** They are not recreated by
  the rename, and nothing errors.
- **Rows are filtered out by the copy.** `INSERT INTO new SELECT ... FROM old`
  with a `WHERE` clause or a join silently drops what it does not select.

A migration like that passes locally, passes CI, and then removes production
data. `migprobe` runs it against a copy of a real database and diffs the schema
before and after, so the loss shows up as a failing check instead of a support
ticket.

[altertable]: https://sqlite.org/lang_altertable.html

## Install

```
pipx install git+https://github.com/xleira/migprobe
```

or, from a checkout:

```
pip install -e .
```

No dependencies. Python 3.9 or newer.

## Use

```
migprobe check migrations/ --db app.db
```

`--db` is the database to start from. It is copied to a temporary file, so the
original is never touched. Without `--db`, `migprobe` starts from an empty
database: it still catches failed statements and rebuilds that drop schema
objects, but it cannot see row counts, so it cannot catch data loss.

Point it at the schema instead of a database when you do not have data to test
with:

```
migprobe check migrations/ --schema schema.sql
```

Empty tables cannot lose rows, so without data the three data-loss checks pass
without testing anything. `migprobe` says so (MS011) instead of printing a green
result that means nothing. Fill empty tables with synthetic rows to get those
checks back:

```
migprobe check migrations/ --schema schema.sql --seed
```

Migrations are applied in the order you give them; a directory is read in sorted
filename order, which is what most runners do.

Other flags:

| Flag | Meaning |
| --- | --- |
| `--json` | Machine-readable output for CI annotations |
| `--fail-on error\|warning\|never` | Which severity exits 1 (default `error`) |
| `--seed` | Fill empty tables with synthetic rows (3 by default) |
| `--rows N` | Rows per empty table when seeding |
| `--verbose` | Also show notes (rebuilds, deletes) |
| `--no-color` | Plain output |
| `migprobe rules` | List every rule and what it means |

Exit codes: `0` clean, `1` findings at or above the `--fail-on` level, `2` bad
input (missing path, unreadable database).

## What it catches

| Code | Severity | Finding |
| --- | --- | --- |
| MS001 | error | An index, trigger or view disappeared and nothing recreated it |
| MS002 | error | A table with rows in it was dropped and not recreated |
| MS003 | error | A column disappeared while the table held rows |
| MS004 | error | A rebuilt table ended with fewer rows than it started with |
| MS005 | error | SQLite rejected a statement |
| MS006 | error | Rows now point at a parent row that no longer exists |
| MS007 | note | A multi-statement migration never opens a transaction |
| MS008 | warning | A column's declared type changed |
| MS009 | note | A table was rebuilt and kept the same row count |
| MS010 | note | Rows were deleted without a schema change |
| MS011 | warning | Every table was empty, so the data-loss checks proved nothing |
| MS012 | error | Statement refused: ATTACH, VACUUM INTO, load_extension or a dot-command |

Notes are hidden unless you pass `--verbose`; warnings are shown and counted;
errors fail the run. `migprobe rules` prints the same list with the reasoning
behind each one.

## In CI

As a GitHub Action, from this repository:

```yaml
# Your own branches only. Do not run this on pull requests from forks.
on:
  push:
    branches: [main]

jobs:
  migrations:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: xleira/migprobe@v0.1.0
        with:
          path: migrations
          db: test/fixtures/app.db
```

As a pre-commit hook:

```yaml
repos:
  - repo: https://github.com/xleira/migprobe
    rev: v0.1.0
    hooks:
      - id: migprobe
```

Or anywhere a shell runs:

```yaml
- run: pipx install git+https://github.com/xleira/migprobe && migprobe check migrations --db app.db
```

## What it runs, and what it will not

`migprobe` is a checker for migrations you already trust: your repository's own
migration directory. It is not a sandbox and not a way to run a stranger's SQL.

- SQL runs against a **temporary copy** of the database. The file passed to
  `--db` is only read.
- SQLite's library API is used, not the `sqlite3` shell, so a line beginning
  with a dot is data, never a command. Those lines are refused and reported
  (MS012), because the shell would treat some of them as commands for the
  operating system.
- `ATTACH`, `DETACH`, `VACUUM INTO` and `load_extension` are refused for the same
  reason: they open, create or execute files outside the copy. There is no flag
  that turns this off.
- Nothing is sandboxed beyond that. Statements run with your user's permissions
  and SQLite is a large language, so only point `migprobe` at migrations from
  your own repository. In CI, run it on your own branches, not on pull requests
  from forks.

## How it works

1. Copy the base database (or build it from `--schema`) into a temporary file.
2. Split each migration file into statements with `sqlite3.complete_statement`,
   which understands string literals, comments and `CREATE TRIGGER ... BEGIN ...
   END` bodies, and keeps the source line for each one.
3. Run one statement, snapshot `sqlite_master`, `PRAGMA table_info` and row
   counts, and diff against the previous snapshot.
4. Reconcile the diffs at the end: an object that disappeared and came back is
   not a finding; an object that disappeared and stayed gone is. A rebuild that
   drops foreign keys transiently inside its own transaction is not a finding
   either; one that leaves orphans is.

Foreign keys are not enforced while the migrations run, because the rebuild
procedure requires `PRAGMA foreign_keys=OFF`; `migprobe` runs
`PRAGMA foreign_key_check` after each statement and reports what survives to the
end.

## What it does not do

- **Postgres, MySQL, anything else.** SQLite only. [squawk] covers Postgres.
- **Know your application.** Dropping a column that nothing reads is still
  reported if the table has rows; `migprobe` cannot tell you the column was
  unused.
- **Replace a backup.** It checks a copy; it does not protect the original.
- **Compare values.** MS004 compares row counts. A rebuild that keeps every row
  but writes the wrong values into them passes, and so does one that swaps
  values between rows.
- **Run `sqlite3` CLI scripts.** Dot-commands (`.read`, `.mode`, `.import`) are
  reported as MS012, not emulated. Plain SQL only.
- **Compare index definitions in full.** An index recreated under a new name
  counts as the same index only when both are plain indexes over the same table
  and columns in the same order, with the same uniqueness, sort direction and
  collation. Partial indexes and expression indexes are always reported when the
  original disappears, because their definitions are not compared.
- **Judge intent.** A deliberate `DELETE` is a note (MS010), a deliberate
  `DROP INDEX` is not reported at all, but a deliberate column drop with rows in
  the table still fails the run. Use `--fail-on warning`, or review the finding,
  when the loss is the point.

## Related tools

[Atlas] and [Ptah] lint migrations for several databases, including SQLite rules
for table rewrites. [squawk] does the same for Postgres. They read the SQL.
`migprobe` runs it and reports what the database says happened, which is why it
can catch a rebuild that forgets one index among twenty, or a copy that drops
rows, without knowing which ORM wrote the file.

[squawk]: https://squawkhq.com/
[Atlas]: https://atlasgo.io/
[Ptah]: https://docs.ptah.run/

## Development

```
python -m pip install -e . pytest
python -m pytest -q
python examples/build_example.py
python -m migprobe check examples/bad --db examples/app.db
```

Layout: `migprobe/sqlsplit.py` (statement splitting), `schema.py` (snapshots and
diffs), `runner.py` (apply, reconcile, report), `rules.py` (the catalogue),
`report.py`, `cli.py`. Tests in `tests/` cover each rule with a real SQLite
database built per test.

## License

MIT.
