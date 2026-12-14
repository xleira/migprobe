"""Read a SQLite schema into a comparable snapshot.

Everything here is derived from SQLite itself (``sqlite_master`` and
``PRAGMA table_info``), never from parsing migration text. That is the whole
point of migprobe: apply the migration, then ask the database what changed.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


def quote_ident(name: str) -> str:
    """Quote an SQLite identifier for use in a statement."""

    return '"' + name.replace('"', '""') + '"'


@dataclass(frozen=True)
class Column:
    name: str
    decl_type: str
    notnull: bool
    default: Optional[str]
    pk: int


@dataclass(frozen=True)
class Table:
    name: str
    columns: Tuple[Column, ...]
    row_count: int
    strict: bool
    without_rowid: bool
    sql: str

    def column(self, name: str) -> Optional[Column]:
        for column in self.columns:
            if column.name.lower() == name.lower():
                return column
        return None

    @property
    def column_names(self) -> List[str]:
        return [column.name for column in self.columns]


@dataclass(frozen=True)
class DbObject:
    """An index, trigger or view."""

    type: str
    name: str
    table: str
    sql: str
    columns: Tuple[str, ...] = ()
    unique: bool = False
    partial: bool = False
    expression: bool = False
    details: Tuple[Tuple[str, int, str], ...] = ()

    @property
    def covers(self) -> Tuple:
        """What the index indexes, for a non-partial index of plain columns.

        Partial indexes and expression indexes are never treated as equivalent
        to anything, because their definitions are not compared: two partial
        indexes over the same columns can filter different rows.
        """

        return (
            self.table.lower(),
            tuple(column.lower() for column in self.columns),
            self.unique,
            self.details,
        )

    @property
    def comparable(self) -> bool:
        return not self.partial and not self.expression

    @property
    def key(self) -> Tuple[str, str]:
        return (self.type, self.name.lower())


@dataclass
class Snapshot:
    tables: Dict[str, Table] = field(default_factory=dict)
    objects: Dict[Tuple[str, str], DbObject] = field(default_factory=dict)

    @property
    def total_rows(self) -> int:
        return sum(table.row_count for table in self.tables.values())

    def object(self, type_: str, name: str) -> Optional[DbObject]:
        return self.objects.get((type_, name.lower()))


@dataclass
class Diff:
    tables_added: List[Table] = field(default_factory=list)
    tables_removed: List[Table] = field(default_factory=list)
    tables_changed: List[Tuple[Table, Table]] = field(default_factory=list)
    objects_added: List[DbObject] = field(default_factory=list)
    objects_removed: List[DbObject] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.tables_added
            or self.tables_removed
            or self.tables_changed
            or self.objects_added
            or self.objects_removed
        )

    @property
    def touched_tables(self) -> List[str]:
        names = [table.name for table in self.tables_added]
        names += [table.name for table in self.tables_removed]
        names += [after.name for _before, after in self.tables_changed]
        return names


def count_rows(conn: sqlite3.Connection, table: str) -> int:
    try:
        row = conn.execute("SELECT COUNT(*) FROM " + quote_ident(table)).fetchone()
    except sqlite3.Error:
        return 0
    return int(row[0]) if row else 0


def snapshot(conn: sqlite3.Connection, count: bool = True) -> Snapshot:
    """Read tables, columns and schema objects into a :class:`Snapshot`."""

    result = Snapshot()

    rows = conn.execute(
        "SELECT type, name, tbl_name, COALESCE(sql, '') FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\'"
    ).fetchall()

    for type_, name, table_name, sql in rows:
        if type_ == "table":
            info = conn.execute("PRAGMA table_info(" + quote_ident(name) + ")").fetchall()
            columns = tuple(
                Column(
                    name=column_name,
                    decl_type=(decl_type or "").upper(),
                    notnull=bool(notnull),
                    default=default,
                    pk=int(pk),
                )
                for _cid, column_name, decl_type, notnull, default, pk in info
            )
            upper_sql = sql.upper()
            result.tables[name.lower()] = Table(
                name=name,
                columns=columns,
                row_count=count_rows(conn, name) if count else 0,
                strict="STRICT" in upper_sql,
                without_rowid="WITHOUT ROWID" in upper_sql,
                sql=sql,
            )
        elif type_ in ("index", "trigger", "view"):
            if name.lower().startswith("sqlite_autoindex"):
                continue
            columns: Tuple[str, ...] = ()
            unique = False
            partial = False
            details: Tuple[Tuple[str, int, str], ...] = ()
            expression = False
            if type_ == "index":
                info = conn.execute("PRAGMA index_xinfo(" + quote_ident(name) + ")").fetchall()
                # index_xinfo: seqno, cid, name, desc, coll, key
                keyed = [row for row in info if len(row) < 6 or int(row[5]) == 1]
                columns = tuple(row[2] for row in keyed if row[2] is not None)
                expression = any(row[2] is None for row in keyed)
                details = tuple(
                    (row[2].lower(), int(row[3]), str(row[4]).lower())
                    for row in keyed
                    if row[2] is not None
                )
                for row in conn.execute("PRAGMA index_list(" + quote_ident(table_name) + ")").fetchall():
                    if row[1] == name:
                        unique = bool(row[2])
                        if len(row) > 4:
                            partial = bool(row[4])
                        break
            obj = DbObject(
                type=type_,
                name=name,
                table=table_name,
                sql=sql,
                columns=columns,
                unique=unique,
                partial=partial,
                expression=expression,
                details=details,
            )
            result.objects[obj.key] = obj

    return result


def diff(before: Snapshot, after: Snapshot) -> Diff:
    """Compare two snapshots."""

    result = Diff()

    for key, table in after.tables.items():
        if key not in before.tables:
            result.tables_added.append(table)

    for key, table in before.tables.items():
        if key not in after.tables:
            result.tables_removed.append(table)

    for key, table_after in after.tables.items():
        table_before = before.tables.get(key)
        if table_before is None:
            continue
        if table_before.columns != table_after.columns or table_before.sql != table_after.sql:
            result.tables_changed.append((table_before, table_after))

    for key, obj in after.objects.items():
        if key not in before.objects:
            result.objects_added.append(obj)

    for key, obj in before.objects.items():
        if key not in after.objects:
            result.objects_removed.append(obj)

    return result
