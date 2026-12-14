"""Apply migrations to a throwaway database and report what broke.

The runner never parses migration SQL to decide what a statement "means". It
snapshots the schema, runs the statement, snapshots again, and diffs. Anything
SQLite accepts is handled, including table rebuilds written by hand, by
Alembic's batch mode, or by a framework that generates them.
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .rules import BY_CODE
from .schema import DbObject, Snapshot, diff, snapshot
from .seed import Seeded, seed
from .sqlsplit import Statement, first_keywords, split_statements


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    file: str
    line: int
    message: str
    hint: str = ""


@dataclass
class StatementRecord:
    file: str
    line: int
    sql: str
    ok: bool
    error: str = ""


@dataclass
class Result:
    findings: List[Finding] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    statements: List[StatementRecord] = field(default_factory=list)
    base: str = "empty database"
    base_tables: int = 0
    base_rows: int = 0
    final_tables: int = 0
    final_rows: int = 0
    seeded: List[Seeded] = field(default_factory=list)
    empty_tables: int = 0

    def count(self, severity: str) -> int:
        return sum(1 for finding in self.findings if finding.severity == severity)

    @property
    def failed(self) -> bool:
        return self.count("error") > 0


class MigrationError(RuntimeError):
    """Raised for problems with the inputs themselves, not with the migrations."""


def _fk_violations(conn: sqlite3.Connection) -> List[Tuple[str, int, str, int]]:
    try:
        return [tuple(row) for row in conn.execute("PRAGMA foreign_key_check").fetchall()]
    except sqlite3.Error:
        return []


def _explicit_drop(sql: str, kind: str, name: str) -> bool:
    words = first_keywords(sql, 3)
    if len(words) < 2 or words[0] != "DROP" or words[1] != kind.upper():
        return False
    return name.lower() in sql.lower()


_UNSAFE = ("ATTACH", "DETACH")


def unsafe_reason(sql: str) -> str:
    """Why a statement is not safe to run, or an empty string if it is."""

    stripped = sql.lstrip()
    if stripped.startswith("."):
        return "sqlite3 CLI dot-command, not SQL"
    words = first_keywords(stripped, 1)
    if words and words[0] in _UNSAFE:
        return f"{words[0]} opens or closes another database file"
    upper = " ".join(stripped.upper().split())
    if "VACUUM INTO" in upper:
        return "VACUUM INTO writes a database file"
    if "LOAD_EXTENSION" in upper:
        return "load_extension runs native code"
    return ""


def _hint_for_error(message: str) -> str:
    lowered = message.lower()
    if "cannot add a not null column with default value null" in lowered:
        return (
            "Adding a NOT NULL column to a table that has rows needs a DEFAULT: "
            "ALTER TABLE t ADD COLUMN c TEXT NOT NULL DEFAULT ''"
        )
    if "duplicate column name" in lowered:
        return "The column already exists; this migration may already have been applied."
    if "no such table" in lowered:
        return "The table does not exist at this point in the migration order."
    if "no such column" in lowered:
        return "The column does not exist at this point; check the order of the migrations."
    if "table" in lowered and "already exists" in lowered:
        return "Use CREATE TABLE IF NOT EXISTS, or this migration has already been applied."
    if "index" in lowered and "already exists" in lowered:
        return "Use CREATE INDEX IF NOT EXISTS, or this migration has already been applied."
    if "foreign key mismatch" in lowered:
        return "The referenced table or its unique key does not exist yet."
    return ""


def _open_base(base_db: Optional[Path], schema_sql: Optional[Path]) -> Tuple[sqlite3.Connection, str, Optional[str]]:
    """Return a connection to a throwaway copy of the base database."""

    if base_db is not None:
        base_db = Path(base_db)
        if not base_db.is_file():
            raise MigrationError(f"database not found: {base_db}")
        handle, temp_path = tempfile.mkstemp(suffix=".db", prefix="migprobe-")
        Path(temp_path).unlink(missing_ok=True)
        shutil.copyfile(base_db, temp_path)
        conn = sqlite3.connect(temp_path, isolation_level=None)
        return conn, f"{base_db} (copy)", temp_path

    conn = sqlite3.connect(":memory:", isolation_level=None)
    if schema_sql is not None:
        schema_sql = Path(schema_sql)
        if not schema_sql.is_file():
            raise MigrationError(f"schema file not found: {schema_sql}")
        text = schema_sql.read_text(encoding="utf-8")
        for statement in split_statements(text):
            try:
                conn.execute(statement.sql)
            except sqlite3.Error as exc:
                raise MigrationError(
                    f"{schema_sql}:{statement.line}: cannot load base schema: {exc}"
                ) from exc
        return conn, f"{schema_sql}", None

    return conn, "empty database", None


def _collect_files(paths: Sequence[Path]) -> List[Path]:
    files: List[Path] = []
    for path in paths:
        path = Path(path)
        if path.is_dir():
            files.extend(sorted(p for p in path.glob("*.sql") if p.is_file()))
        elif path.is_file():
            files.append(path)
        else:
            raise MigrationError(f"not found: {path}")
    if not files:
        raise MigrationError("no .sql files found")
    return files


def check(
    paths: Sequence[Path],
    base_db: Optional[Path] = None,
    schema_sql: Optional[Path] = None,
    seed_rows: int = 0,
) -> Result:
    """Apply the migrations in *paths* and return what changed."""

    files = _collect_files(paths)
    result = Result(files=[str(path) for path in files])

    conn, base_label, temp_path = _open_base(base_db, schema_sql)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        if seed_rows:
            result.seeded = seed(conn, seed_rows)
        base = snapshot(conn)
        fk_baseline = _fk_violations(conn)
        fk_seen = {(table, parent) for table, _rowid, parent, _fkid in fk_baseline}
        # (table, parent) -> where the violation first appeared; reported only if
        # it survives to the end of the run, because a rebuild violates foreign
        # keys transiently inside its own transaction.
        fk_first_seen: Dict[Tuple[str, str], Tuple[str, int]] = {}
        result.base = base_label
        result.base_tables = len(base.tables)
        result.base_rows = base.total_rows
        result.empty_tables = sum(1 for table in base.tables.values() if table.row_count == 0)
        if result.empty_tables:
            result.findings.append(
                Finding(
                    code="MS011",
                    severity=BY_CODE["MS011"].severity,
                    file=str(files[0]),
                    line=1,
                    message=(
                        f"{result.empty_tables} table(s) had no rows, so the data-loss "
                        "checks had nothing to test"
                    ),
                    hint=(
                        "Point --db at a database with data, or pass --seed to fill "
                        "empty tables with synthetic rows."
                    ),
                )
            )

        # object key -> (file, line, sql) where it was last removed
        removed_objects: Dict[Tuple[str, str], Tuple[str, int, str]] = {}
        removed_details: Dict[Tuple[str, str], DbObject] = {}
        # table key -> rows at the moment it was dropped
        removed_rows: Dict[str, int] = {}
        # table key -> (file, line) of the last statement that touched it
        last_touch: Dict[str, Tuple[str, int]] = {}
        # table key -> whether it was dropped and recreated in this run
        rebuilt: Dict[str, bool] = {}
        # table key -> (file, line, rows deleted)
        deletions: Dict[str, Tuple[str, int, int]] = {}

        for path in files:
            text = Path(path).read_text(encoding="utf-8")
            statements = split_statements(text)
            _check_transaction(Path(path), statements, result)

            for statement in statements:
                reason = unsafe_reason(statement.sql)
                if reason:
                    result.findings.append(
                        Finding(
                            code="MS012",
                            severity=BY_CODE["MS012"].severity,
                            file=str(path),
                            line=statement.line,
                            message=f"not run: {reason}",
                            hint=(
                                "migprobe runs trusted migrations only: this statement "
                                "reaches outside the database copy, so it is not run."
                            ),
                        )
                    )
                    result.statements.append(
                        StatementRecord(
                            file=str(path),
                            line=statement.line,
                            sql=statement.sql,
                            ok=False,
                            error=f"blocked: {reason}",
                        )
                    )
                    continue

                before = snapshot(conn)
                error = None
                try:
                    conn.execute(statement.sql)
                except sqlite3.Error as exc:
                    error = str(exc)

                after = snapshot(conn)
                change = diff(before, after)

                for table in change.tables_removed:
                    key = table.name.lower()
                    removed_rows[key] = table.row_count
                for table in change.tables_added:
                    key = table.name.lower()
                    if key in removed_rows:
                        rebuilt[key] = True
                for name in change.touched_tables:
                    last_touch[name.lower()] = (str(path), statement.line)

                for obj in change.objects_removed:
                    removed_objects[obj.key] = (str(path), statement.line, statement.sql)
                    removed_details[obj.key] = obj
                for obj in change.objects_added:
                    gone = removed_details.get(obj.key)
                    if gone is None:
                        continue
                    if (
                        gone.covers == obj.covers
                        and gone.partial == obj.partial
                        and gone.expression == obj.expression
                    ):
                        removed_objects.pop(obj.key, None)

                for before_table, after_table in change.tables_changed:
                    key = before_table.name.lower()
                    lost = before_table.row_count - after_table.row_count
                    if lost > 0 and before_table.columns == after_table.columns:
                        previous = deletions.get(key)
                        deletions[key] = (
                            str(path),
                            statement.line,
                            (previous[2] if previous else 0) + lost,
                        )

                for table, _rowid, parent, _fkid in _fk_violations(conn):
                    key = (table, parent)
                    if key in fk_seen:
                        continue
                    fk_seen.add(key)
                    fk_first_seen[key] = (str(path), statement.line)

                result.statements.append(
                    StatementRecord(
                        file=str(path),
                        line=statement.line,
                        sql=statement.sql,
                        ok=error is None,
                        error=error or "",
                    )
                )

                if error is not None:
                    result.findings.append(
                        Finding(
                            code="MS005",
                            severity=BY_CODE["MS005"].severity,
                            file=str(path),
                            line=statement.line,
                            message=f"statement failed: {error}",
                            hint=_hint_for_error(error),
                        )
                    )

        final = snapshot(conn)
        result.final_tables = len(final.tables)
        result.final_rows = final.total_rows

        _check_lost_objects(result, removed_objects, final, removed_details)
        _check_lost_tables(result, base, final, removed_rows, last_touch, files)
        _check_lost_columns(result, base, final, last_touch, files)
        _check_lost_rows(
            result,
            base,
            final,
            last_touch,
            rebuilt,
            deletions,
            files,
            {item.table.lower() for item in result.seeded},
        )
        _check_types(result, base, final, last_touch, files)
        _check_foreign_keys(result, _fk_violations(conn), fk_seen, fk_first_seen, files)
        _check_rebuilds(result, base, final, rebuilt, last_touch)

        result.findings.sort(key=lambda f: (f.file, f.line, f.code))
        return result
    finally:
        conn.close()
        if temp_path:
            Path(temp_path).unlink(missing_ok=True)


def _check_transaction(path: Path, statements: List[Statement], result: Result) -> None:
    if len(statements) < 2:
        return
    for statement in statements:
        words = first_keywords(statement.sql, 1)
        if words and words[0] in ("BEGIN", "SAVEPOINT"):
            return
    result.findings.append(
        Finding(
            code="MS007",
            severity=BY_CODE["MS007"].severity,
            file=str(path),
            line=statements[0].line,
            message=f"{len(statements)} statements with no BEGIN/COMMIT",
            hint="Wrap the file in BEGIN; ... COMMIT; or have the runner wrap each migration.",
        )
    )


def _check_lost_objects(
    result: Result,
    removed_objects: Dict[Tuple[str, str], Tuple[str, int, str]],
    final: Snapshot,
    removed_details: Dict[Tuple[str, str], "DbObject"],
) -> None:
    equivalent = {
        obj.covers for obj in final.objects.values() if obj.type == "index" and obj.comparable
    }
    for (kind, _name), (file, line, sql) in sorted(removed_objects.items()):
        current = final.objects.get((kind, _name))
        if current is not None:
            gone = removed_details.get((kind, _name))
            if kind != "index" or gone is None:
                continue
            if (
                gone.partial == current.partial
                and gone.expression == current.expression
                and gone.covers == current.covers
            ):
                continue
            result.findings.append(
                Finding(
                    code="MS001",
                    severity=BY_CODE["MS001"].severity,
                    file=file,
                    line=line,
                    message=(
                        f"index {_name} was dropped and recreated with a different "
                        "definition"
                    ),
                    hint=(
                        "Check the WHERE clause, the expressions, the column order and "
                        "the sort direction against the original index."
                    ),
                )
            )
            continue
        if _explicit_drop(sql, kind, _name):
            continue
        gone = removed_details.get((kind, _name))
        if kind == "index" and gone is not None and gone.comparable and gone.covers in equivalent:
            # A rebuild that recreates the index under a new name still indexes
            # the same columns; that is not a loss.
            continue
        result.findings.append(
            Finding(
                code="MS001",
                severity=BY_CODE["MS001"].severity,
                file=file,
                line=line,
                message=f"{kind} {_name} disappeared and was not recreated",
                hint="Recreate it after the rebuild, or drop it on purpose with DROP "
                f"{kind.upper()} {_name}.",
            )
        )


def _location(last_touch: Dict[str, Tuple[str, int]], files: List[Path], table: str) -> Tuple[str, int]:
    if table in last_touch:
        return last_touch[table]
    return (str(files[0]), 1)


def _check_lost_tables(
    result: Result,
    base: Snapshot,
    final: Snapshot,
    removed_rows: Dict[str, int],
    last_touch: Dict[str, Tuple[str, int]],
    files: List[Path],
) -> None:
    for key, table in base.tables.items():
        if key in final.tables:
            continue
        rows = removed_rows.get(key, table.row_count)
        if rows <= 0:
            continue
        file, line = _location(last_touch, files, key)
        result.findings.append(
            Finding(
                code="MS002",
                severity=BY_CODE["MS002"].severity,
                file=file,
                line=line,
                message=f"table {table.name} was dropped with {rows} row(s) in it",
                hint="Copy the data somewhere first, or confirm the table is meant to go.",
            )
        )


def _check_lost_columns(
    result: Result,
    base: Snapshot,
    final: Snapshot,
    last_touch: Dict[str, Tuple[str, int]],
    files: List[Path],
) -> None:
    for key, before_table in base.tables.items():
        after_table = final.tables.get(key)
        if after_table is None:
            continue
        rows = max(before_table.row_count, after_table.row_count)
        if rows <= 0:
            continue
        after_names = {name.lower() for name in after_table.column_names}
        for column in before_table.columns:
            if column.name.lower() in after_names:
                continue
            file, line = _location(last_touch, files, key)
            result.findings.append(
                Finding(
                    code="MS003",
                    severity=BY_CODE["MS003"].severity,
                    file=file,
                    line=line,
                    message=(
                        f"column {before_table.name}.{column.name} was dropped while the "
                        f"table held {rows} row(s)"
                    ),
                    hint="Copy the values into a new column or table before dropping it.",
                )
            )


def _check_lost_rows(
    result: Result,
    base: Snapshot,
    final: Snapshot,
    last_touch: Dict[str, Tuple[str, int]],
    rebuilt: Dict[str, bool],
    deletions: Dict[str, Tuple[str, int, int]],
    files: List[Path],
    seeded: set,
) -> None:
    for key, before_table in base.tables.items():
        after_table = final.tables.get(key)
        if after_table is None:
            continue
        lost = before_table.row_count - after_table.row_count
        if lost <= 0:
            continue
        file, line = _location(last_touch, files, key)
        if before_table.columns != after_table.columns or before_table.sql != after_table.sql:
            result.findings.append(
                Finding(
                    code="MS004",
                    severity=BY_CODE["MS004"].severity,
                    file=file,
                    line=line,
                    message=(
                        f"table {before_table.name} was rebuilt and lost {lost} "
                        f"{'synthetic ' if key in seeded else ''}row(s) "
                        f"({before_table.row_count} before, {after_table.row_count} after)"
                    ),
                    hint="The INSERT ... SELECT that rebuilds the table is filtering rows "
                    "out; check its WHERE clause and joins.",
                )
            )
        else:
            deletion = deletions.get(key)
            result.findings.append(
                Finding(
                    code="MS010",
                    severity=BY_CODE["MS010"].severity,
                    file=deletion[0] if deletion else file,
                    line=deletion[1] if deletion else line,
                    message=(
                        f"{lost} row(s) deleted from {before_table.name} "
                        f"({before_table.row_count} before, {after_table.row_count} after)"
                    ),
                )
            )


def _check_types(
    result: Result,
    base: Snapshot,
    final: Snapshot,
    last_touch: Dict[str, Tuple[str, int]],
    files: List[Path],
) -> None:
    for key, before_table in base.tables.items():
        after_table = final.tables.get(key)
        if after_table is None:
            continue
        file, line = _location(last_touch, files, key)
        for before_column in before_table.columns:
            after_column = after_table.column(before_column.name)
            if after_column is None:
                continue
            if before_column.decl_type == after_column.decl_type:
                continue
            result.findings.append(
                Finding(
                    code="MS008",
                    severity=BY_CODE["MS008"].severity,
                    file=file,
                    line=line,
                    message=(
                        f"column {before_table.name}.{before_column.name} changed type "
                        f"from {before_column.decl_type or 'none'} to "
                        f"{after_column.decl_type or 'none'}"
                    ),
                    hint="SQLite converts values to the new affinity on rebuild; check "
                    "that stored values still compare and sort the way you expect.",
                )
            )


def _check_foreign_keys(
    result: Result,
    final_violations: List[Tuple[str, int, str, int]],
    seen: set,
    first_seen: Dict[Tuple[str, str], Tuple[str, int]],
    files: List[Path],
) -> None:
    reported = set()
    for table, _rowid, parent, _fkid in final_violations:
        key = (table, parent)
        if key not in seen or key in reported:
            continue
        reported.add(key)
        file, line = first_seen.get(key, (str(files[0]), 1))
        result.findings.append(
            Finding(
                code="MS006",
                severity=BY_CODE["MS006"].severity,
                file=file,
                line=line,
                message=f"rows in {table} now point at a missing row in {parent}",
                hint=(
                    "SQLite does not enforce foreign keys unless PRAGMA foreign_keys "
                    "is on; recreate or re-point the orphaned rows, or delete them on "
                    "purpose."
                ),
            )
        )


def _check_rebuilds(
    result: Result,
    base: Snapshot,
    final: Snapshot,
    rebuilt: Dict[str, bool],
    last_touch: Dict[str, Tuple[str, int]],
) -> None:
    for key in rebuilt:
        before_table = base.tables.get(key)
        after_table = final.tables.get(key)
        if before_table is None or after_table is None:
            continue
        if before_table.columns != after_table.columns:
            continue
        if before_table.row_count != after_table.row_count:
            continue
        location = last_touch.get(key)
        if location is None:
            continue
        result.findings.append(
            Finding(
                code="MS009",
                severity=BY_CODE["MS009"].severity,
                file=location[0],
                line=location[1],
                message=(
                    f"table {after_table.name} was rebuilt and kept the same row count"
                ),
            )
        )
