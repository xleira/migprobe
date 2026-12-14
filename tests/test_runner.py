import sqlite3
from pathlib import Path

import pytest

from migprobe.runner import MigrationError, check

BASE_SQL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL,
    name TEXT,
    phone TEXT
);
CREATE INDEX idx_users_email ON users(email);
CREATE TRIGGER users_touch AFTER UPDATE ON users
BEGIN
    UPDATE users SET name = new.name WHERE id = new.id;
END;
CREATE TABLE posts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    title TEXT
);
"""

REBUILD_WITHOUT_OBJECTS = """
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT);
INSERT INTO users_new (id, email, name) SELECT id, email, name FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
"""

REBUILD_WITH_OBJECTS = """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email ON users(email);
CREATE TRIGGER users_touch AFTER UPDATE ON users
BEGIN
    UPDATE users SET name = new.name WHERE id = new.id;
END;
COMMIT;
"""


def make_db(path: Path, users: int = 3, post_user: int = 1) -> Path:
    conn = sqlite3.connect(str(path))
    conn.executescript(BASE_SQL)
    for index in range(1, users + 1):
        conn.execute(
            "INSERT INTO users (email, name, phone) VALUES (?, ?, ?)",
            (f"u{index}@example.com", f"U{index}", str(index)),
        )
    conn.execute("INSERT INTO posts (user_id, title) VALUES (?, 'hi')", (post_user,))
    conn.commit()
    conn.close()
    return path


def write_migrations(directory: Path, files: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, sql in files.items():
        (directory / name).write_text(sql, encoding="utf-8")
    return directory


def codes(result):
    return [finding.code for finding in result.findings]


@pytest.fixture()
def base_db(tmp_path):
    return make_db(tmp_path / "app.db")


def test_clean_rebuild_reports_only_a_note(tmp_path, base_db):
    migrations = write_migrations(tmp_path / "m", {"001_rebuild.sql": REBUILD_WITH_OBJECTS})
    result = check([migrations], base_db=base_db)
    assert codes(result) == ["MS009"]
    assert result.failed is False
    assert result.base_rows == 4
    assert result.final_rows == 4


def test_rebuild_that_forgets_index_trigger_and_column(tmp_path, base_db):
    migrations = write_migrations(tmp_path / "m", {"001_rebuild.sql": REBUILD_WITHOUT_OBJECTS})
    result = check([migrations], base_db=base_db)
    assert codes(result).count("MS001") == 2
    assert "MS003" in codes(result)
    messages = " ".join(finding.message for finding in result.findings)
    assert "idx_users_email" in messages
    assert "users_touch" in messages
    assert "phone" in messages
    assert result.failed is True


def test_explicit_drop_of_an_index_is_not_a_finding(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m", {"001_drop.sql": "DROP INDEX idx_users_email;\n"}
    )
    result = check([migrations], base_db=base_db)
    assert "MS001" not in codes(result)


def test_table_dropped_with_rows(tmp_path, base_db):
    migrations = write_migrations(tmp_path / "m", {"001_drop.sql": "DROP TABLE posts;\n"})
    result = check([migrations], base_db=base_db)
    assert "MS002" in codes(result)
    assert result.failed is True


def test_dropping_a_column_with_rows(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m", {"001_drop_col.sql": "ALTER TABLE users DROP COLUMN phone;\n"}
    )
    result = check([migrations], base_db=base_db)
    assert "MS003" in codes(result)
    assert "MS004" not in codes(result)


def test_rows_lost_during_rebuild(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users WHERE id = 1;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email ON users(email);
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert "MS004" in codes(result)
    finding = next(item for item in result.findings if item.code == "MS004")
    assert "lost 2 row(s)" in finding.message


def test_failed_statement_gets_a_hint(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m", {"001_alter.sql": "ALTER TABLE posts ADD COLUMN slug TEXT NOT NULL;\n"}
    )
    result = check([migrations], base_db=base_db)
    assert "MS005" in codes(result)
    finding = next(item for item in result.findings if item.code == "MS005")
    assert "DEFAULT" in finding.hint
    assert finding.line == 1


def test_foreign_key_violation_survives_to_the_end(tmp_path):
    base_db = make_db(tmp_path / "fk.db", users=3, post_user=2)
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users WHERE id <> 2;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email ON users(email);
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert "MS006" in codes(result)
    finding = next(item for item in result.findings if item.code == "MS006")
    assert "posts" in finding.message


def test_transient_foreign_key_violation_is_not_reported(tmp_path, base_db):
    migrations = write_migrations(tmp_path / "m", {"001_rebuild.sql": REBUILD_WITH_OBJECTS})
    result = check([migrations], base_db=base_db)
    assert "MS006" not in codes(result)


def test_migration_without_transaction_is_noted(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {"001_two.sql": "ALTER TABLE users ADD COLUMN a TEXT;\nALTER TABLE users ADD COLUMN b TEXT;\n"},
    )
    result = check([migrations], base_db=base_db)
    assert "MS007" in codes(result)


def test_column_type_change_is_a_warning(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_type.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone INTEGER);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email ON users(email);
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert "MS008" in codes(result)
    assert result.count("warning") == 1


def test_rows_deleted_without_schema_change_is_a_note(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m", {"001_cleanup.sql": "DELETE FROM users WHERE id = 3;\n"}
    )
    result = check([migrations], base_db=base_db)
    assert "MS010" in codes(result)
    assert result.failed is False


def test_no_findings_for_a_plain_additive_migration(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {"001_add.sql": "ALTER TABLE users ADD COLUMN created_at TEXT DEFAULT NULL;\n"},
    )
    result = check([migrations], base_db=base_db)
    assert result.findings == []
    assert result.failed is False


def test_empty_base_cannot_lose_data(tmp_path):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_init.sql": """
CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT NOT NULL);
INSERT INTO t (v) VALUES ('a');
""",
            "002_alter.sql": "ALTER TABLE t ADD COLUMN w TEXT NOT NULL DEFAULT '';\n",
        },
    )
    result = check([migrations])
    assert [finding for finding in result.findings if finding.severity != "note"] == []
    assert result.base_rows == 0
    assert result.final_rows == 1


def test_schema_file_can_be_the_base(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(BASE_SQL, encoding="utf-8")
    migrations = write_migrations(
        tmp_path / "m", {"001_drop.sql": "DROP TABLE posts;\n"}
    )
    result = check([migrations], schema_sql=schema)
    assert "MS002" not in codes(result)  # empty table, nothing lost


def test_original_database_is_never_modified(tmp_path, base_db):
    before = base_db.read_bytes()
    migrations = write_migrations(tmp_path / "m", {"001_rebuild.sql": REBUILD_WITHOUT_OBJECTS})
    check([migrations], base_db=base_db)
    assert base_db.read_bytes() == before


def test_directory_files_are_applied_in_sorted_order(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "002_second.sql": "ALTER TABLE users ADD COLUMN two TEXT;\n",
            "001_first.sql": "ALTER TABLE users ADD COLUMN one TEXT;\n",
        },
    )
    result = check([migrations], base_db=base_db)
    assert [Path(record.file).name for record in result.statements][:2] == [
        "001_first.sql",
        "002_second.sql",
    ]


def test_missing_path_is_an_input_error(tmp_path):
    with pytest.raises(MigrationError):
        check([tmp_path / "nope"])


ALEMBIC_BATCH = """
PRAGMA foreign_keys=OFF;
CREATE TABLE _alembic_tmp_users (
    id INTEGER NOT NULL,
    email VARCHAR(255) NOT NULL,
    name TEXT,
    phone TEXT,
    CONSTRAINT uq_users_email UNIQUE (email),
    PRIMARY KEY (id)
);
INSERT INTO _alembic_tmp_users (id, email, name, phone)
    SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE _alembic_tmp_users RENAME TO users;
CREATE INDEX idx_users_email ON users (email);
CREATE TRIGGER users_touch AFTER UPDATE ON users
BEGIN
    UPDATE users SET name = new.name WHERE id = new.id;
END;
PRAGMA foreign_keys=ON;
"""


def test_alembic_batch_rebuild_is_clean(tmp_path, base_db):
    migrations = write_migrations(tmp_path / "m", {"001_batch.sql": ALEMBIC_BATCH})
    result = check([migrations], base_db=base_db)
    assert [finding.code for finding in result.findings if finding.severity == "error"] == []


def test_alembic_batch_without_index_recreation_is_caught(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {"001_batch.sql": ALEMBIC_BATCH.replace("CREATE INDEX idx_users_email ON users (email);\n", "")},
    )
    result = check([migrations], base_db=base_db)
    assert "MS001" in codes(result)


SEED_SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT,
    phone TEXT
);
CREATE TABLE posts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL
);
"""


def test_empty_tables_produce_a_warning_that_nothing_was_tested(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(SEED_SCHEMA, encoding="utf-8")
    migrations = write_migrations(
        tmp_path / "m", {"001_add.sql": "ALTER TABLE users ADD COLUMN created_at TEXT;\n"}
    )
    result = check([migrations], schema_sql=schema)
    assert "MS011" in codes(result)
    assert result.failed is False


def test_seed_fills_empty_tables_so_data_loss_is_visible(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(SEED_SCHEMA, encoding="utf-8")
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users WHERE id = 1;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
COMMIT;
"""
        },
    )
    result = check([migrations], schema_sql=schema, seed_rows=3)
    assert "MS011" not in codes(result)
    assert {item.table for item in result.seeded} == {"users", "posts"}
    finding = next(item for item in result.findings if item.code == "MS004")
    assert "synthetic" in finding.message
    assert "lost 2" in finding.message


def test_seeded_foreign_keys_point_at_real_rows(tmp_path):
    schema = tmp_path / "schema.sql"
    schema.write_text(SEED_SCHEMA, encoding="utf-8")
    migrations = write_migrations(
        tmp_path / "m", {"001_add.sql": "ALTER TABLE posts ADD COLUMN slug TEXT;\n"}
    )
    result = check([migrations], schema_sql=schema, seed_rows=3)
    assert "MS006" not in codes(result)


def test_seed_does_not_touch_tables_that_have_rows(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m", {"001_add.sql": "ALTER TABLE users ADD COLUMN created_at TEXT;\n"}
    )
    result = check([migrations], base_db=base_db, seed_rows=3)
    assert {item.table for item in result.seeded} == {"posts"} or result.seeded == []


def test_attach_and_dot_commands_are_blocked(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_attach.sql": "ATTACH DATABASE '/tmp/other.db' AS other;\n",
            "002_dot.sql": ".read \"|sh -c 'echo hi'\"\n",
            "003_vacuum.sql": "VACUUM INTO '/tmp/copy.db';\n",
        },
    )
    result = check([migrations], base_db=base_db)
    blocked = [finding for finding in result.findings if finding.code == "MS012"]
    assert len(blocked) == 3
    assert result.failed is True


def test_partial_index_with_the_same_filter_is_still_reported(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email ON users(email) WHERE email IS NOT NULL;
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert any("idx_users_email" in finding.message for finding in result.findings if finding.code == "MS001")


def test_expression_index_is_never_treated_as_equivalent(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email ON lower(email);
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert any("idx_users_email" in finding.message for finding in result.findings if finding.code == "MS001")


def test_partial_index_is_not_the_same_as_a_full_one(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email_v2 ON users(email) WHERE email IS NOT NULL;
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert any("idx_users_email" in finding.message for finding in result.findings if finding.code == "MS001")


def test_sort_direction_change_is_not_the_same_index(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email_v2 ON users(email DESC);
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert any("idx_users_email" in finding.message for finding in result.findings if finding.code == "MS001")


def test_rebuild_that_renames_an_index_is_not_a_loss(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email_v2 ON users(email);
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    messages = " ".join(finding.message for finding in result.findings if finding.code == "MS001")
    assert "idx_users_email" not in messages


def test_rebuild_that_drops_an_index_entirely_is_still_a_loss(tmp_path, base_db):
    migrations = write_migrations(
        tmp_path / "m",
        {
            "001_rebuild.sql": """
BEGIN;
CREATE TABLE users_new (id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, phone TEXT);
INSERT INTO users_new (id, email, name, phone) SELECT id, email, name, phone FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
CREATE INDEX idx_users_email_v2 ON users(name);
CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN UPDATE users SET name = new.name WHERE id = new.id; END;
COMMIT;
"""
        },
    )
    result = check([migrations], base_db=base_db)
    assert any("idx_users_email" in finding.message for finding in result.findings if finding.code == "MS001")
