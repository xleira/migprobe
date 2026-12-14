# Roadmap

What is missing, in the order it matters. Nothing here is promised; issues and
pull requests that pick one up are welcome.

## 0.2

- **Framework adapters.** Most SQLite projects do not keep loose `.sql` files;
  they use Django, Alembic, Drizzle, golang-migrate or sqlx. Reading those
  directories is what turns "install and point it at a folder" into zero setup.
- **A baseline file.** Legacy migrations already contain findings, and a check
  that fails on day one gets removed rather than fixed. A committed baseline
  makes the first run green and new losses red.
- **PR output.** A schema diff (tables, columns, indexes before and after) in
  the job summary, so a reviewer sees what the migration changed without reading
  the SQL.

## Later

- Sampling guard for large databases (`--max-rows`), so counting rows stays
  cheap.
- A `--dry-run` mode that reports what would change without writing anything,
  for people who want to point it at a copy of production.
- Postgres support, if the apply-and-diff approach proves worth porting.
