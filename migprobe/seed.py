"""Fill empty tables with synthetic rows.

Data-loss checks need rows. Most CI databases are empty, which would make
"nothing was lost" mean "nothing was there". Seeding gives every table a few
rows so a rebuild that filters rows out, or a DROP that takes a table with it,
has something to lose.

The rows are obviously fake (``users_1``, ids from 1) and are only inserted
into tables that are already empty.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .schema import quote_ident, snapshot


@dataclass
class Seeded:
    table: str
    rows: int


def _hidden_columns(conn: sqlite3.Connection, table: str) -> Dict[str, int]:
    """Map column name -> hidden flag, so generated columns can be skipped."""

    try:
        rows = conn.execute("PRAGMA table_xinfo(" + quote_ident(table) + ")").fetchall()
    except sqlite3.Error:
        return {}
    return {row[1]: int(row[-1]) for row in rows}


def _foreign_keys(conn: sqlite3.Connection, table: str) -> Dict[str, Tuple[str, str]]:
    """Map local column -> (parent table, parent column)."""

    try:
        rows = conn.execute("PRAGMA foreign_key_list(" + quote_ident(table) + ")").fetchall()
    except sqlite3.Error:
        return {}
    result = {}
    for row in rows:
        parent_table = row[2]
        from_column = row[3]
        to_column = row[4] or "id"
        if from_column:
            result[from_column.lower()] = (parent_table, to_column)
    return result


def _order(conn: sqlite3.Connection, tables: List[str]) -> List[str]:
    """Parents before children, so foreign keys point at rows that exist."""

    parents = {table: {fk[0].lower() for fk in _foreign_keys(conn, table).values()} for table in tables}
    ordered: List[str] = []
    remaining = list(tables)

    while remaining:
        progressed = False
        for table in list(remaining):
            dependencies = parents[table] - {table.lower()}
            if all(dependency in [done.lower() for done in ordered] for dependency in dependencies):
                ordered.append(table)
                remaining.remove(table)
                progressed = True
        if not progressed:
            ordered.extend(remaining)
            break
    return ordered


def _value(decl_type: str, table: str, column: str, index: int):
    upper = decl_type.upper()
    if "INT" in upper:
        return index + 1
    if any(word in upper for word in ("REAL", "FLOA", "DOUB", "NUM", "DEC")):
        return index + 0.5
    if "BLOB" in upper:
        return sqlite3.Binary(b"x")
    return f"{table}_{column}_{index + 1}"


def seed(conn: sqlite3.Connection, rows: int = 3) -> List[Seeded]:
    """Insert *rows* synthetic rows into every empty table. Returns what it did."""

    if rows <= 0:
        return []

    current = snapshot(conn, count=True)
    empty = [table.name for table in current.tables.values() if table.row_count == 0]
    if not empty:
        return []

    generated_ids: Dict[str, List[int]] = {}
    seeded: List[Seeded] = []

    for name in _order(conn, empty):
        table = current.tables[name.lower()]
        hidden = _hidden_columns(conn, table.name)
        foreign_keys = _foreign_keys(conn, table.name)

        columns = []
        for column in table.columns:
            if hidden.get(column.name, 0) != 0:
                continue
            columns.append(column)
        if not columns:
            continue

        identifiers = [column.name for column in columns]
        placeholders = ", ".join("?" for _ in identifiers)
        statement = (
            "INSERT INTO "
            + quote_ident(table.name)
            + " ("
            + ", ".join(quote_ident(name) for name in identifiers)
            + ") VALUES ("
            + placeholders
            + ")"
        )

        inserted = 0
        ids: List[int] = []
        for index in range(rows):
            values = []
            for column in columns:
                parent = foreign_keys.get(column.name.lower())
                if parent is not None and generated_ids.get(parent[0].lower()):
                    parents = generated_ids[parent[0].lower()]
                    values.append(parents[index % len(parents)])
                    continue
                values.append(_value(column.decl_type, table.name, column.name, index))
            try:
                conn.execute(statement, values)
            except sqlite3.Error:
                break
            inserted += 1
            pk = columns[0]
            if pk.pk and "INT" in pk.decl_type.upper():
                ids.append(index + 1)

        if ids:
            generated_ids[table.name.lower()] = ids
        if inserted:
            seeded.append(Seeded(table=table.name, rows=inserted))

    return seeded
