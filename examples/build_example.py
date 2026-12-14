"""Rebuild examples/app.db, the demo database the examples run against.

Run it from the repository root:  python examples/build_example.py
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

HERE = Path(__file__).parent
DB = HERE / "app.db"

SCHEMA = """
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
    user_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL
);
CREATE INDEX idx_posts_user ON posts(user_id);
"""

USERS = [
    ("ada@example.com", "Ada", "+44 20 7946 0001"),
    ("grace@example.com", "Grace", "+1 202 555 0143"),
    ("alan@example.com", "Alan", "+44 20 7946 0002"),
]

POSTS = [
    (1, "On computable numbers"),
    (1, "Notes on the analytical engine"),
    (2, "COBOL and the flow-matic"),
    (3, "Bletchley in winter"),
    (3, "A short note on chess"),
]


def main() -> None:
    DB.unlink(missing_ok=True)
    conn = sqlite3.connect(DB)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO users (email, name, phone) VALUES (?, ?, ?)", USERS)
    conn.executemany("INSERT INTO posts (user_id, title) VALUES (?, ?)", POSTS)
    conn.commit()
    conn.close()
    print(f"wrote {DB}")


if __name__ == "__main__":
    main()
