# Prior art and documented demand

This file records why `migprobe` exists and what it does differently from the
tools already in the space. It is kept in the repository so the claims in the
README can be checked.

## The problem is documented by SQLite itself

- [ALTER TABLE](https://sqlite.org/lang_altertable.html) — SQLite's own page
  describes the twelve-step table rebuild that most `ALTER TABLE` changes
  require, and warns that "the steps are extremely error-prone" and that
  indexes and triggers must be recreated by hand.
- [Alembic: Running "Batch" Migrations for SQLite](https://alembic.sqlalchemy.org/en/latest/batch.html)
  — SQLAlchemy's migration tool ships a whole mode whose job is to generate the
  rebuild, because SQLite cannot alter constraints in place.
- [Simon Willison, "Executing advanced ALTER TABLE operations in SQLite"](https://simonwillison.net/2020/Sep/23/sqlite-advanced-alter-table/)
  — a widely shared walkthrough of the same procedure, written because the
  manual steps are so easy to get wrong.
- [Changing a Column Type in SQLite: The Table Rebuild and What It Deletes](https://schemity.com/blog/sqlite-change-column-type-table-rebuild/)
  — the failure mode in the title is exactly MS001/MS003.
- [sqlite-lsp issue #19, "Migration linting"](https://github.com/toba/sqlite-lsp/issues/19)
  — users asking for static analysis of SQLite migration files, with rules for
  dropped columns and table rebuilds.

## Existing tools, and where they stop

| Tool | Approach | Gap |
| --- | --- | --- |
| [sqlite-doctor](https://github.com/kholdrex/sqlite-doctor) | Rust crate, "checks SQLite migration SQL for table rebuilds that can delete or change dependent rows, or drop indexes and triggers" (its README) | Reads the SQL; a rebuild written differently is missed |
| [Atlas](https://atlasgo.io/) / [Ptah](https://docs.ptah.run/) | Lint rules per engine, including SQLite rewrites | Rules are pattern-based and engine-specific; Atlas is open-source with a commercial cloud, Ptah is a hosted product |
| [squawk](https://squawkhq.com/) | Postgres migration linter | Postgres only |
| [migrations-safe](https://github.com/NahuelMosse/migrations-safe) | npm CLI + action for migration review | Not SQLite-specific; rule based |
| Alembic batch mode | Generates a correct rebuild | Only for migrations Alembic itself writes |

`migprobe` takes a different position: it never decides what a statement means.
It applies it to a throwaway copy of a database and diffs what SQLite reports
before and after. A rebuild is caught whoever wrote it, and row-count findings
(MS004) are possible because the migration is run against data. It does not
compare values, and it does not compare the definitions of partial or expression
indexes, so those are reported conservatively.

## What is still missing

- No Postgres or MySQL support.
- No awareness of application code, so an unused column still fails the run.
- Data-loss checks need `--db`; without a database there are no rows to lose.
