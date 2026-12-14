-- BellexFire AI Sandbox schema (SQLite). One database file per organization.
-- Login tables follow spec v1.27 §31.9, adapted from Postgres to SQLite. Times are unix seconds (REAL).
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id                 INTEGER PRIMARY KEY,
    email              TEXT NOT NULL UNIQUE CHECK (email = lower(email) AND instr(email, '@') > 1),
    email_key          TEXT NOT NULL,
    session_version    INTEGER NOT NULL DEFAULT 1,
    passkey_handle     BLOB UNIQUE,
    first_name         TEXT,
    last_name          TEXT,
    email_verified_at  REAL,
    created_at         REAL NOT NULL DEFAULT (unixepoch('subsec')),
    last_login_at      REAL,
    status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
    is_test            INTEGER NOT NULL DEFAULT 0,
    website            TEXT
);
CREATE INDEX IF NOT EXISTS users_email_key_idx ON users (email_key);

-- §31.7: an operator is a normal user plus one row here. Rows are added by scripts/add_operator.sh only.
-- operator: people + documents. editor: documents. viewer: no extra rights yet.
CREATE TABLE IF NOT EXISTS admin_users (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('operator','editor','viewer')),
    created_at  REAL NOT NULL DEFAULT (unixepoch('subsec'))
);

CREATE TABLE IF NOT EXISTS tokens (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose     TEXT NOT NULL CHECK (purpose IN ('login','verify','email')),
    data        TEXT NOT NULL DEFAULT '',
    expires_at  REAL NOT NULL,
    used_at     REAL
);
CREATE INDEX IF NOT EXISTS tokens_user_idx ON tokens (user_id);

CREATE TABLE IF NOT EXISTS passkeys (
    id             INTEGER PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    credential_id  BLOB NOT NULL UNIQUE,
    public_key     BLOB NOT NULL,
    sign_count     INTEGER NOT NULL DEFAULT 0,
    transports     TEXT NOT NULL DEFAULT '[]',
    device         TEXT,
    created_at     REAL NOT NULL DEFAULT (unixepoch('subsec')),
    last_used_at   REAL
);
CREATE INDEX IF NOT EXISTS passkeys_user_idx ON passkeys (user_id);

CREATE TABLE IF NOT EXISTS ended_sessions (
    sid       TEXT PRIMARY KEY,
    ended_at  REAL NOT NULL DEFAULT (unixepoch('subsec'))
);

-- §32.1: key is a sha256 (of an email or a daily-salted visitor hash), never a raw IP.
CREATE TABLE IF NOT EXISTS rate_hits (
    name  TEXT NOT NULL,
    key   TEXT NOT NULL,
    ts    REAL NOT NULL DEFAULT (unixepoch('subsec'))
);
CREATE INDEX IF NOT EXISTS rate_hits_idx ON rate_hits (name, key, ts);

-- §31.3 rule 7: sign-in links are blanked after sending.
CREATE TABLE IF NOT EXISTS outbox (
    id          INTEGER PRIMARY KEY,
    to_email    TEXT NOT NULL,
    kind        TEXT NOT NULL,
    subject     TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  REAL NOT NULL DEFAULT (unixepoch('subsec')),
    claimed_at  REAL,
    sent_at     REAL,
    tries       INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    provider_id TEXT NOT NULL DEFAULT ''
);

-- §17: every login, link use, email change, role change, document change.
CREATE TABLE IF NOT EXISTS audit_log (
    id             INTEGER PRIMARY KEY,
    ts             REAL NOT NULL DEFAULT (unixepoch('subsec')),
    actor_user_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action         TEXT NOT NULL,
    target         TEXT,
    detail         TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS heartbeat_log (
    id      INTEGER PRIMARY KEY,
    ts      REAL NOT NULL DEFAULT (unixepoch('subsec')),
    job     TEXT NOT NULL,
    status  TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT ''
);

-- ---- the sandbox itself ----
CREATE TABLE IF NOT EXISTS conversations (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    model       TEXT NOT NULL,
    created_at  REAL NOT NULL DEFAULT (unixepoch('subsec'))
);
CREATE INDEX IF NOT EXISTS conversations_user_idx ON conversations (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id               INTEGER PRIMARY KEY,
    conversation_id  INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content          TEXT NOT NULL,
    sources          TEXT NOT NULL DEFAULT '[]',
    created_at       REAL NOT NULL DEFAULT (unixepoch('subsec'))
);
CREATE INDEX IF NOT EXISTS messages_conv_idx ON messages (conversation_id, id);

-- The organization's document library. Text is kept; the uploaded file itself is not.
CREATE TABLE IF NOT EXISTS documents (
    id           INTEGER PRIMARY KEY,
    filename     TEXT NOT NULL,
    uploaded_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    sections     INTEGER NOT NULL,
    created_at   REAL NOT NULL DEFAULT (unixepoch('subsec'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS sections USING fts5(
    text, doc_id UNINDEXED, page UNINDEXED, tokenize = 'porter unicode61');

-- New accounts wait for an operator's approval before they can chat (keeps bots off the compute).
CREATE TABLE IF NOT EXISTS approvals (
    user_id      INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    approved_at  REAL NOT NULL DEFAULT (unixepoch('subsec')),
    approved_by  INTEGER REFERENCES users(id) ON DELETE SET NULL
);

-- Operator switches. manual_approval: '1' = new accounts wait for approval, '0' = approved at signup.
CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
INSERT OR IGNORE INTO settings (key, value) VALUES ('manual_approval', '0');
