"""Split a SQL file into statements, keeping source line numbers.

The standard library has no SQL parser, but :func:`sqlite3.complete_statement`
is the next best thing: it understands string literals, comments, and
``CREATE TRIGGER ... BEGIN ... END`` bodies. Using it as the oracle means a
semicolon inside a string, or inside a trigger body, never splits a statement.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class Statement:
    """One SQL statement and where it starts in its file."""

    sql: str
    line: int
    index: int


def split_statements(text: str) -> List[Statement]:
    """Return the statements in *text* with 1-based start lines.

    A trailing statement without a semicolon is still returned, because
    migration runners accept it and so should we.
    """

    statements: List[Statement] = []
    buffer: List[str] = []
    start_line = None
    line = 1

    for char in text:
        if start_line is None:
            if char.isspace():
                if char == "\n":
                    line += 1
                continue
            start_line = line

        buffer.append(char)

        if char == "\n":
            line += 1

        if char == ";":
            candidate = "".join(buffer)
            if sqlite3.complete_statement(candidate):
                sql = candidate.strip()
                if has_sql_tokens(sql):
                    statements.append(
                        Statement(
                            sql=sql,
                            line=(start_line or line) + leading_comment_lines(sql),
                            index=len(statements),
                        )
                    )
                buffer = []
                start_line = None

    tail = "".join(buffer).strip()
    if tail and has_sql_tokens(tail):
        statements.append(
            Statement(
                sql=tail,
                line=(start_line or line) + leading_comment_lines(tail),
                index=len(statements),
            )
        )

    return statements


def has_sql_tokens(sql: str) -> bool:
    """True when *sql* contains something other than whitespace and comments."""

    i = 0
    length = len(sql)
    while i < length:
        char = sql[i]
        if char.isspace():
            i += 1
            continue
        if char == "-" and i + 1 < length and sql[i + 1] == "-":
            newline = sql.find("\n", i)
            if newline == -1:
                return False
            i = newline + 1
            continue
        if char == "/" and i + 1 < length and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                return False
            i = end + 2
            continue
        return True
    return False


def leading_comment_lines(sql: str) -> int:
    """Number of lines taken by comments and blanks before the first token."""

    lines = 0
    i = 0
    length = len(sql)
    while i < length:
        char = sql[i]
        if char == "\n":
            lines += 1
            i += 1
            continue
        if char.isspace():
            i += 1
            continue
        if char == "-" and i + 1 < length and sql[i + 1] == "-":
            newline = sql.find("\n", i)
            if newline == -1:
                return lines
            i = newline
            continue
        if char == "/" and i + 1 < length and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                return lines
            lines += sql.count("\n", i, end)
            i = end + 2
            continue
        break
    return lines


def first_keywords(sql: str, count: int = 3) -> List[str]:
    """Return the first *count* bare words of a statement, upper-cased.

    Used for cheap statement classification (``DROP INDEX``, ``BEGIN`` ...).
    Quoted identifiers are skipped rather than guessed at.
    """

    words: List[str] = []
    i = 0
    length = len(sql)
    while i < length and len(words) < count:
        char = sql[i]
        if char.isspace():
            i += 1
            continue
        if char == "-" and i + 1 < length and sql[i + 1] == "-":
            newline = sql.find("\n", i)
            if newline == -1:
                break
            i = newline + 1
            continue
        if char == "/" and i + 1 < length and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                break
            i = end + 2
            continue
        if char in "\"'`[":
            break
        start = i
        while i < length and (sql[i].isalnum() or sql[i] == "_"):
            i += 1
        if i == start:
            break
        words.append(sql[start:i].upper())
    return words
