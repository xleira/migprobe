-- Add a UNIQUE constraint to users.email, keeping the data and the schema
-- objects that hang off the table.
BEGIN;

CREATE TABLE users_new (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT,
    phone TEXT
);

INSERT INTO users_new (id, email, name, phone)
SELECT id, email, name, phone FROM users;

DROP TABLE users;

ALTER TABLE users_new RENAME TO users;

CREATE INDEX idx_users_email ON users(email);

CREATE TRIGGER users_touch AFTER UPDATE ON users
BEGIN
    UPDATE users SET name = new.name WHERE id = new.id;
END;

COMMIT;
