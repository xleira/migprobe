"""The rule catalogue.

Each rule has a stable code so CI output, baselines and docs can refer to it.
Severities: ``error`` fails the run by default, ``warning`` is printed and
counted, ``note`` is printed only with ``--verbose``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class Rule:
    code: str
    severity: str
    title: str
    detail: str


RULES: List[Rule] = [
    Rule(
        code="MS001",
        severity="error",
        title="index, trigger or view lost",
        detail=(
            "A schema object that existed before the migrations is gone afterwards and "
            "nothing in the run recreated it. Dropping and recreating a table (the "
            "twelve-step rebuild SQLite requires) silently takes its indexes and "
            "triggers with it."
        ),
    ),
    Rule(
        code="MS002",
        severity="error",
        title="table dropped with rows in it",
        detail=(
            "A table that held rows was dropped and no later statement recreated it. "
            "Any data in it is gone."
        ),
    ),
    Rule(
        code="MS003",
        severity="error",
        title="column dropped with rows in the table",
        detail=(
            "A column that existed before the migrations is missing afterwards while "
            "the table held rows. Dropping a column discards its values."
        ),
    ),
    Rule(
        code="MS004",
        severity="error",
        title="rows lost during a table rebuild",
        detail=(
            "The table's schema changed and it ended the run with fewer rows than it "
            "started with. A rebuild that copies rows with a filtered or joined SELECT "
            "silently drops the rows it did not select."
        ),
    ),
    Rule(
        code="MS005",
        severity="error",
        title="statement failed",
        detail=(
            "SQLite rejected the statement. A migration that fails here would stop the "
            "deploy, or leave a half-applied schema if the runner is not wrapping each "
            "migration in a transaction."
        ),
    ),
    Rule(
        code="MS006",
        severity="error",
        title="foreign key violation introduced",
        detail=(
            "After the migrations, PRAGMA foreign_key_check reports rows whose parent "
            "row no longer exists. SQLite does not enforce foreign keys unless "
            "PRAGMA foreign_keys is on, so a rebuild can orphan rows without any error."
        ),
    ),
    Rule(
        code="MS007",
        severity="note",
        title="migration is not wrapped in a transaction",
        detail=(
            "The file contains more than one statement and never opens a transaction. "
            "If statement three fails, statements one and two are already committed."
        ),
    ),
    Rule(
        code="MS008",
        severity="warning",
        title="column type changed",
        detail=(
            "The declared type of a column changed. SQLite compares and sorts by "
            "type affinity, so a rebuild that changes the type can change how existing "
            "values compare, sort and round-trip."
        ),
    ),
    Rule(
        code="MS009",
        severity="note",
        title="table rebuilt",
        detail=(
            "The table was dropped and recreated in this run, which is how SQLite "
            "implements most ALTER TABLE changes. Reported so a reviewer can see the "
            "rebuild even when the row count is unchanged."
        ),
    ),
    Rule(
        code="MS012",
        severity="error",
        title="statement blocked for safety",
        detail=(
            "The statement can reach outside the temporary database copy: ATTACH "
            "and DETACH open another file, VACUUM INTO writes a new one, "
            "load_extension runs native code, and a line starting with a dot is a "
            "sqlite3 CLI command, not SQL. migprobe runs trusted migrations only and "
            "refuses to run any of these."
        ),
    ),
    Rule(
        code="MS011",
        severity="warning",
        title="data-loss checks did not run",
        detail=(
            "Every table was empty, so MS002, MS003 and MS004 had nothing to lose "
            "and passed without testing anything. Point --db at a database with "
            "data, or pass --seed to fill empty tables with synthetic rows."
        ),
    ),
    Rule(
        code="MS010",
        severity="note",
        title="rows deleted",
        detail=(
            "The migrations removed rows from a table without changing its schema. "
            "Usually intentional (cleanup, backfill); reported so it is visible in the "
            "diff review."
        ),
    ),
]

BY_CODE: Dict[str, Rule] = {rule.code: rule for rule in RULES}
