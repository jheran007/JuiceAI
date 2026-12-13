"""SQLite run store: chats, messages, tool calls, and the per-chat resources
(PRs, artifacts, files, links) that the desktop app's inspector will show."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL REFERENCES chats(id),
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL REFERENCES chats(id),
    name TEXT NOT NULL,
    arguments TEXT NOT NULL,
    result TEXT NOT NULL,
    is_error INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL REFERENCES chats(id),
    type TEXT NOT NULL,          -- pr | artifact | file | link | run
    ref TEXT NOT NULL,           -- URL, path, or external id
    title TEXT NOT NULL,
    status TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(chat_id, type, ref)
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        # The API server runs agent turns in worker threads; each call is short and
        # serialised by the server's lock, so sharing one connection is safe.
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def new_chat(self, title: str, model: str) -> str:
        chat_id = uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO chats VALUES (?, ?, ?, ?)", (chat_id, title[:120], model, _now())
        )
        self.conn.commit()
        return chat_id

    def add_message(self, chat_id: str, role: str, content: str, usage: Any = None) -> None:
        self.conn.execute(
            "INSERT INTO messages (chat_id, role, content, input_tokens, output_tokens, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                chat_id,
                role,
                content,
                getattr(usage, "input_tokens", 0),
                getattr(usage, "output_tokens", 0),
                _now(),
            ),
        )
        self.conn.commit()

    def add_tool_call(
        self, chat_id: str, name: str, arguments: dict, result: str, is_error: bool
    ) -> None:
        self.conn.execute(
            "INSERT INTO tool_calls (chat_id, name, arguments, result, is_error, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (chat_id, name, json.dumps(arguments), result[:10_000], int(is_error), _now()),
        )
        self.conn.commit()

    def upsert_resource(
        self, chat_id: str, type_: str, ref: str, title: str, status: str | None = None
    ) -> None:
        now = _now()
        self.conn.execute(
            "INSERT INTO resources (chat_id, type, ref, title, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(chat_id, type, ref) DO UPDATE SET"
            " title=excluded.title, status=excluded.status, updated_at=excluded.updated_at",
            (chat_id, type_, ref, title, status, now, now),
        )
        self.conn.commit()

    def resources(self, chat_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM resources WHERE chat_id = ? ORDER BY type, updated_at DESC", (chat_id,)
        ).fetchall()

    def recent_chats(self, limit: int = 20, query: str = "") -> list[sqlite3.Row]:
        """Chats, most recently active first, with token and resource counts."""
        return self.conn.execute(
            "SELECT c.*,"
            " (SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM messages m"
            "  WHERE m.chat_id = c.id) AS tokens,"
            " COALESCE((SELECT MAX(created_at) FROM messages m WHERE m.chat_id = c.id),"
            "  c.created_at) AS last_at,"
            " (SELECT COUNT(*) FROM resources r WHERE r.chat_id = c.id AND r.type = 'pr') AS prs,"
            " (SELECT COUNT(*) FROM resources r WHERE r.chat_id = c.id AND r.type = 'artifact')"
            "  AS artifacts,"
            " (SELECT COUNT(*) FROM resources r WHERE r.chat_id = c.id AND r.type = 'file')"
            "  AS files,"
            " (SELECT COUNT(*) FROM resources r WHERE r.chat_id = c.id AND r.type = 'link')"
            "  AS links"
            " FROM chats c WHERE c.title LIKE ? ESCAPE '\\'"
            " ORDER BY last_at DESC, c.created_at DESC LIMIT ?",
            ("%" + _like_escape(query) + "%", limit),
        ).fetchall()

    def get_chat(self, chat_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()

    def messages(self, chat_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM messages WHERE chat_id = ? ORDER BY id", (chat_id,)
        ).fetchall()

    def update_chat(self, chat_id: str, title: str | None = None, model: str | None = None) -> None:
        if title is not None:
            self.conn.execute("UPDATE chats SET title = ? WHERE id = ?", (title[:120], chat_id))
        if model is not None:
            self.conn.execute("UPDATE chats SET model = ? WHERE id = ?", (model, chat_id))
        self.conn.commit()

    def delete_chat(self, chat_id: str) -> None:
        for table in ("messages", "tool_calls", "resources"):
            self.conn.execute(f"DELETE FROM {table} WHERE chat_id = ?", (chat_id,))  # noqa: S608
        self.conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
        self.conn.commit()


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
