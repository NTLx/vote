CREATE TABLE IF NOT EXISTS voters (
    id TEXT PRIMARY KEY,
    nickname TEXT NOT NULL,
    nickname_key TEXT NOT NULL UNIQUE,
    password_hash TEXT,
    auth_version INTEGER NOT NULL DEFAULT 0,
    registered_at TEXT,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS admin_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    voter_id TEXT NOT NULL UNIQUE REFERENCES voters(id)
);

CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('single', 'multiple')),
    is_open INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0, 1)),
    creator_id TEXT REFERENCES voters(id),
    deadline TEXT,
    last_activity_at TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS poll_sequence (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS options (
    id INTEGER PRIMARY KEY,
    poll_id INTEGER NOT NULL REFERENCES polls(id),
    label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS selections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    option_id INTEGER NOT NULL REFERENCES options(id),
    voter_id TEXT NOT NULL REFERENCES voters(id),
    selected_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (option_id, voter_id)
);

CREATE INDEX IF NOT EXISTS options_poll ON options (poll_id);
