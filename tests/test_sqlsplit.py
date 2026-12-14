from migprobe.sqlsplit import first_keywords, has_sql_tokens, split_statements


def test_simple_statements_keep_line_numbers():
    text = "CREATE TABLE a (id INTEGER);\n\nCREATE TABLE b (id INTEGER);\n"
    statements = split_statements(text)
    assert [statement.line for statement in statements] == [1, 3]
    assert statements[0].sql == "CREATE TABLE a (id INTEGER);"
    assert [statement.index for statement in statements] == [0, 1]


def test_semicolon_inside_string_does_not_split():
    text = "INSERT INTO a (v) VALUES ('one; two');\nSELECT 1;\n"
    statements = split_statements(text)
    assert len(statements) == 2
    assert "one; two" in statements[0].sql


def test_trigger_body_is_one_statement():
    text = (
        "CREATE TRIGGER t AFTER UPDATE ON a\n"
        "BEGIN\n"
        "  UPDATE a SET v = new.v WHERE id = new.id;\n"
        "  UPDATE b SET v = 1;\n"
        "END;\n"
        "SELECT 1;\n"
    )
    statements = split_statements(text)
    assert len(statements) == 2
    assert statements[0].line == 1
    assert statements[1].line == 6
    assert statements[0].sql.endswith("END;")


def test_comments_are_not_statements():
    text = "-- a leading comment\n/* block */\nCREATE TABLE a (id INTEGER);\n-- trailing\n"
    statements = split_statements(text)
    assert len(statements) == 1
    assert statements[0].line == 3


def test_statement_without_trailing_semicolon_is_kept():
    statements = split_statements("CREATE TABLE a (id INTEGER)")
    assert len(statements) == 1
    assert statements[0].sql == "CREATE TABLE a (id INTEGER)"


def test_line_number_after_multiline_statement():
    text = "CREATE TABLE a (\n  id INTEGER\n);\nSELECT 1;\n"
    statements = split_statements(text)
    assert statements[1].line == 4


def test_has_sql_tokens():
    assert has_sql_tokens("SELECT 1")
    assert not has_sql_tokens("   \n\t ")
    assert not has_sql_tokens("-- only a comment\n")
    assert not has_sql_tokens("/* only\n a comment */")


def test_first_keywords():
    assert first_keywords("drop index if exists idx_a;") == ["DROP", "INDEX", "IF"]
    assert first_keywords("  BEGIN;") == ["BEGIN"]
    assert first_keywords('DROP TABLE "users";') == ["DROP", "TABLE"]
