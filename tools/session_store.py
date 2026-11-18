"""Thread-safe session stores used by the HTTP and MCP adapters."""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path
from threading import RLock
from typing import Any, Protocol


Session = dict[str, Any]


class SessionStore(Protocol):
    def put(self, session: Session) -> Session:
        """Persist and return a detached copy of a session."""

    def get(self, session_id: str) -> Session:
        """Load a session or raise ``KeyError``."""


class MemorySessionStore:
    """In-memory store retained for tests and explicitly ephemeral deployments."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = RLock()

    def put(self, session: Session) -> Session:
        detached = copy.deepcopy(session)
        with self._lock:
            self._sessions[str(detached["session_id"])] = detached
        return copy.deepcopy(detached)

    def get(self, session_id: str) -> Session:
        with self._lock:
            try:
                return copy.deepcopy(self._sessions[session_id])
            except KeyError as exc:
                raise KeyError(session_id) from exc


class SQLiteSessionStore:
    """Small durable store with SQLite WAL for local or single-host deployments."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                updated_at TEXT NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        self._connection.commit()

    def put(self, session: Session) -> Session:
        detached = copy.deepcopy(session)
        session_id = str(detached["session_id"])
        updated_at = str(detached.get("updated_at", ""))
        payload = json.dumps(detached, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO sessions (session_id, updated_at, payload)
                VALUES (?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    payload = excluded.payload
                """,
                (session_id, updated_at, payload),
            )
            self._connection.commit()
        return copy.deepcopy(detached)

    def get(self, session_id: str) -> Session:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if row is None:
            raise KeyError(session_id)
        value = json.loads(row[0])
        if not isinstance(value, dict):
            raise ValueError(f"stored session {session_id!r} is not a JSON object")
        return value

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> "SQLiteSessionStore":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
