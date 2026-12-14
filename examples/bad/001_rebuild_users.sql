-- Add a UNIQUE constraint to users.email.
--
-- SQLite cannot ALTER a constraint, so the table has to be rebuilt: create a
-- new table, copy the rows, drop the old one, rename. Easy to get wrong.
CREATE TABLE users_new (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT
);

INSERT INTO users_new (id, email, name)
SELECT id, email, name FROM users;

DROP TABLE users;

ALTER TABLE users_new RENAME TO users;
