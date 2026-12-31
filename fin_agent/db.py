import sqlite3
import os

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('Asset','Liability','Equity','Revenue','Expense'))
);

CREATE TABLE IF NOT EXISTS journal_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_date TEXT NOT NULL,
    memo TEXT,
    source_file TEXT,
    source_row INTEGER
);

CREATE TABLE IF NOT EXISTS journal_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL REFERENCES journal_entries(id),
    account_code TEXT NOT NULL REFERENCES accounts(code),
    debit REAL NOT NULL DEFAULT 0,
    credit REAL NOT NULL DEFAULT 0
);

-- Audit trail of every ingest run (who/what/when/outcome)
CREATE TABLE IF NOT EXISTS ingest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    started_at TEXT DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL CHECK (status IN ('ok','partial','failed')),
    entries INTEGER DEFAULT 0,
    lines INTEGER DEFAULT 0,
    duplicates INTEGER DEFAULT 0,
    error TEXT
);

-- Vanna-style memory of validated question->SQL pairs
CREATE TABLE IF NOT EXISTS question_sql_pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT NOT NULL,
    sql_text TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- WrenAI-style saved custom reports generated from a prompt
CREATE TABLE IF NOT EXISTS custom_reports (
    name TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    sql_text TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS raw_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file TEXT,
    source_row INTEGER,
    content_hash TEXT,
    payload TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_raw_hash ON raw_records(content_hash);

CREATE INDEX IF NOT EXISTS idx_lines_entry ON journal_lines(entry_id);
CREATE INDEX IF NOT EXISTS idx_entries_date ON journal_entries(entry_date);
"""

ACCOUNT_TYPES = {
    "asset": "Asset", "liability": "Liability", "equity": "Equity",
    "revenue": "Revenue", "income": "Revenue", "expense": "Expense",
    "cost": "Expense",
}


def connect(db_path="finledger.db"):
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    # Prod-grade SQLite settings: WAL for concurrent readers + writer,
    # busy timeout instead of immediate SQLITE_BUSY errors.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn):
    cols = [r[1] for r in conn.execute("PRAGMA table_info(raw_records)")]
    if "content_hash" not in cols:
        conn.execute("ALTER TABLE raw_records ADD COLUMN content_hash TEXT")
        conn.commit()
        conn.executescript(SCHEMA)


def ensure_account(conn, code, name=None, type_=None):
    row = conn.execute("SELECT code FROM accounts WHERE code=?", (code,)).fetchone()
    if row:
        return
    name = name or code
    type_ = ACCOUNT_TYPES.get((type_ or "").lower(), "Expense") if type_ else "Expense"
    conn.execute("INSERT INTO accounts (code, name, type) VALUES (?,?,?)",
                 (code, name, type_))
