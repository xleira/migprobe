import json
import sqlite3

from migprobe.cli import main
from tests.test_runner import BASE_SQL, REBUILD_WITHOUT_OBJECTS, make_db, write_migrations


def test_clean_run_exits_zero(tmp_path, capsys):
    base = make_db(tmp_path / "app.db")
    migrations = write_migrations(
        tmp_path / "m", {"001_add.sql": "ALTER TABLE users ADD COLUMN created_at TEXT;\n"}
    )
    code = main(["check", str(migrations), "--db", str(base), "--no-color"])
    output = capsys.readouterr().out
    assert code == 0
    assert "No problems found." in output


def test_errors_exit_one(tmp_path, capsys):
    base = make_db(tmp_path / "app.db")
    migrations = write_migrations(tmp_path / "m", {"001_rebuild.sql": REBUILD_WITHOUT_OBJECTS})
    code = main(["check", str(migrations), "--db", str(base), "--no-color"])
    output = capsys.readouterr().out
    assert code == 1
    assert "MS001" in output
    assert "error" in output


def test_fail_on_never_exits_zero(tmp_path):
    base = make_db(tmp_path / "app.db")
    migrations = write_migrations(tmp_path / "m", {"001_rebuild.sql": REBUILD_WITHOUT_OBJECTS})
    code = main(["check", str(migrations), "--db", str(base), "--fail-on", "never"])
    assert code == 0


def test_fail_on_warning_counts_warnings(tmp_path):
    base = make_db(tmp_path / "app.db")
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
    assert main(["check", str(migrations), "--db", str(base), "--fail-on", "warning"]) == 1
    assert main(["check", str(migrations), "--db", str(base)]) == 0


def test_json_output(tmp_path, capsys):
    base = make_db(tmp_path / "app.db")
    migrations = write_migrations(tmp_path / "m", {"001_rebuild.sql": REBUILD_WITHOUT_OBJECTS})
    main(["check", str(migrations), "--db", str(base), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["error"] >= 3
    assert payload["statements"] == 4
    finding = payload["findings"][0]
    assert set(finding) == {"code", "severity", "file", "line", "message", "hint"}


def test_notes_hidden_unless_verbose(tmp_path, capsys):
    base = make_db(tmp_path / "app.db")
    migrations = write_migrations(tmp_path / "m", {"001_two.sql": "ALTER TABLE users ADD COLUMN a TEXT;\nALTER TABLE users ADD COLUMN b TEXT;\n"})
    main(["check", str(migrations), "--db", str(base), "--no-color"])
    plain = capsys.readouterr().out
    assert "MS007" not in plain
    assert "1 note (use --verbose)" in plain

    main(["check", str(migrations), "--db", str(base), "--no-color", "--verbose"])
    verbose = capsys.readouterr().out
    assert "MS007" in verbose


def test_rules_command_lists_every_code(capsys):
    assert main(["rules"]) == 0
    output = capsys.readouterr().out
    for code in ("MS001", "MS002", "MS003", "MS004", "MS005", "MS006", "MS007", "MS008", "MS009", "MS010"):
        assert code in output


def test_missing_path_exits_two(tmp_path, capsys):
    assert main(["check", str(tmp_path / "nope")]) == 2
    assert "not found" in capsys.readouterr().err


def test_default_migrations_directory(tmp_path, monkeypatch, capsys):
    base = make_db(tmp_path / "app.db")
    write_migrations(
        tmp_path / "migrations", {"001_add.sql": "ALTER TABLE users ADD COLUMN created_at TEXT;\n"}
    )
    monkeypatch.chdir(tmp_path)
    assert main(["check", "--db", str(base), "--no-color"]) == 0
    assert "No problems found." in capsys.readouterr().out


def test_schema_base_and_usage_error(tmp_path, capsys):
    schema = tmp_path / "schema.sql"
    schema.write_text(BASE_SQL, encoding="utf-8")
    migrations = write_migrations(
        tmp_path / "m", {"001_add.sql": "ALTER TABLE users ADD COLUMN created_at TEXT;\n"}
    )
    assert main(["check", str(migrations), "--schema", str(schema), "--no-color"]) == 0

    assert main(["check", str(migrations), "--db", str(tmp_path / "missing.db")]) == 2
    assert "database not found" in capsys.readouterr().err


def test_help_without_command_exits_two(capsys):
    assert main([]) == 2
    assert "usage" in capsys.readouterr().out.lower()


def test_seed_flag_fills_rows(tmp_path, capsys):
    schema = tmp_path / "schema.sql"
    schema.write_text(
        "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT NOT NULL);\n", encoding="utf-8"
    )
    migrations = write_migrations(tmp_path / "m", {"001_add.sql": "ALTER TABLE t ADD COLUMN w TEXT;\n"})
    assert main(["check", str(migrations), "--schema", str(schema), "--no-color"]) == 0
    assert "MS011" in capsys.readouterr().out

    assert main(["check", str(migrations), "--schema", str(schema), "--seed", "--no-color"]) == 0
    output = capsys.readouterr().out
    assert "seeded synthetic rows" in output
    assert "MS011" not in output
