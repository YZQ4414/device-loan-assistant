"""SQLite 连接与表结构。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    asset_id TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    model    TEXT NOT NULL,
    location TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS loans (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    register_ref   TEXT,
    asset_id       TEXT NOT NULL REFERENCES devices(asset_id),
    borrower       TEXT NOT NULL,
    purpose        TEXT NOT NULL DEFAULT '',
    lend_time      TEXT NOT NULL,
    lend_teacher   TEXT NOT NULL,
    due_date       TEXT,
    return_time    TEXT,
    return_teacher TEXT,
    source         TEXT NOT NULL DEFAULT 'ui',
    source_text    TEXT,
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_loans_register_ref
    ON loans(register_ref) WHERE register_ref IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_loans_asset ON loans(asset_id, return_time);
"""


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    target = Path(path) if path else db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn
