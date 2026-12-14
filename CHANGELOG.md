# Changelog

## 0.1.0 - 2026-12-14

First release.

- `migprobe check` applies SQLite migrations to a throwaway copy of a database
  and diffs the schema and row counts before and after each statement.
- Rules MS001-MS010: lost indexes, triggers and views; dropped tables and
  columns with rows; rows lost in a rebuild; failed statements; foreign keys
  left pointing at missing rows; migrations without a transaction; changed
  column types; rebuilds; deletes.
- MS011 when every table is empty, so a green run cannot mean "nothing to lose".
- MS012 refuses ATTACH, VACUUM INTO, load_extension and sqlite3 dot-commands:
  they reach outside the database copy, and there is no flag to allow them.
- `--seed` / `--rows` fill empty tables with synthetic rows.
- `--json`, `--fail-on`, `--verbose`, `--db`, `--schema`.
- Composite GitHub Action and a pre-commit hook.
