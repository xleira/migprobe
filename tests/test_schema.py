import sqlite3

from migprobe.schema import diff, quote_ident, snapshot


def build(sql):
    conn = sqlite3.connect(":memory:")
    conn.executescript(sql)
    return conn


def test_snapshot_reads_tables_columns_and_objects():
    conn = build(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL DEFAULT '');
        CREATE INDEX idx_users_email ON users(email);
        CREATE VIEW active_users AS SELECT * FROM users;
        CREATE TRIGGER users_touch AFTER UPDATE ON users BEGIN SELECT 1; END;
        INSERT INTO users (email) VALUES ('a@x'), ('b@x');
        """
    )
    snap = snapshot(conn)
    table = snap.tables["users"]
    assert [column.name for column in table.columns] == ["id", "email"]
    assert table.column("email").notnull is True
    assert table.column("email").default == "''"
    assert table.row_count == 2
    assert snap.object("index", "idx_users_email") is not None
    assert snap.object("view", "active_users") is not None
    assert snap.object("trigger", "users_touch") is not None
    assert snap.total_rows == 2


def test_snapshot_skips_internal_tables():
    conn = build("CREATE TABLE a (id INTEGER PRIMARY KEY AUTOINCREMENT); INSERT INTO a DEFAULT VALUES;")
    snap = snapshot(conn)
    assert "sqlite_sequence" not in snap.tables
    assert list(snap.tables) == ["a"]


def test_diff_reports_added_removed_and_changed():
    conn = build("CREATE TABLE a (id INTEGER); CREATE INDEX idx_a ON a(id);")
    before = snapshot(conn)
    conn.executescript("ALTER TABLE a ADD COLUMN b TEXT; DROP INDEX idx_a; CREATE TABLE c (id INTEGER);")
    after = snapshot(conn)
    change = diff(before, after)
    assert [table.name for table in change.tables_added] == ["c"]
    assert change.tables_removed == []
    assert [after_table.name for _before, after_table in change.tables_changed] == ["a"]
    assert [obj.name for obj in change.objects_removed] == ["idx_a"]
    assert change.is_empty is False


def test_quote_ident_escapes_double_quotes():
    assert quote_ident("weird name") == '"weird name"'
    assert quote_ident('a"b') == '"a""b"'
