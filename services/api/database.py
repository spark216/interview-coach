from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active', 'completed')),
    question_ids TEXT NOT NULL,
    current_index INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS attempts (
    id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(id),
    topic_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    manual_transcript TEXT NOT NULL DEFAULT '',
    self_score INTEGER NOT NULL CHECK(self_score BETWEEN 0 AND 2),
    note TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    audio_path TEXT,
    audio_mime TEXT,
    audio_sha256 TEXT,
    audio_size INTEGER,
    review_resolved_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(session_id, question_id)
);

CREATE INDEX IF NOT EXISTS attempts_session_idx ON attempts(session_id);
CREATE INDEX IF NOT EXISTS attempts_topic_idx ON attempts(topic_id, created_at);
CREATE INDEX IF NOT EXISTS attempts_review_idx ON attempts(self_score, review_resolved_at);

CREATE TABLE IF NOT EXISTS project_follow_ups (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    result_json TEXT NOT NULL
);
"""


class Database:
    def __init__(self, runtime_dir: Path):
        self.path = runtime_dir / "retest.sqlite3"
        self.runtime_dir = runtime_dir
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(SCHEMA)
