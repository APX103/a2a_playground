"""SQLite database initialization and connection management."""

from __future__ import annotations

from pathlib import Path

import aiosqlite


_CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS agents (
    name TEXT PRIMARY KEY,
    type TEXT NOT NULL DEFAULT 'helloworld',
    url TEXT NOT NULL,
    port INTEGER NOT NULL,
    skills_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'disconnected',
    connected_at TEXT,
    agent_card_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    local_task_id TEXT NOT NULL,
    server_task_id TEXT,
    agent_name TEXT NOT NULL,
    context_id TEXT,
    state TEXT NOT NULL DEFAULT 'PENDING',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    context_id TEXT,
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL,
    agent_name TEXT NOT NULL,
    target_agent TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',
    duration_ms INTEGER
);

CREATE INDEX IF NOT EXISTS idx_tasks_agent ON tasks(agent_name);
CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state);
CREATE INDEX IF NOT EXISTS idx_tasks_context ON tasks(context_id);
CREATE INDEX IF NOT EXISTS idx_messages_task ON messages(task_id);
CREATE INDEX IF NOT EXISTS idx_traces_task ON traces(task_id);
CREATE INDEX IF NOT EXISTS idx_traces_agent ON traces(agent_name);
"""

_MIGRATION_ADD_CONTEXT_TO_TRACES = """
ALTER TABLE traces ADD COLUMN context_id TEXT;
CREATE INDEX IF NOT EXISTS idx_traces_context ON traces(context_id);
"""

_MIGRATION_BACKFILL_TRACES_CONTEXT = """
UPDATE traces SET context_id = (
    SELECT t.context_id FROM tasks t WHERE t.local_task_id = traces.task_id
) WHERE context_id IS NULL AND task_id IN (SELECT local_task_id FROM tasks WHERE context_id IS NOT NULL);
"""

_MIGRATION_ADD_SECRET_TO_AGENTS = """
ALTER TABLE agents ADD COLUMN secret TEXT NOT NULL DEFAULT '';
"""


class Database:
    def __init__(self, path: str | Path = "./data/a2a.db") -> None:
        self.path = Path(path)
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(str(self.path))
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(_CREATE_TABLES_SQL)
        await self._db.commit()
        try:
            await self._db.executescript(_MIGRATION_ADD_CONTEXT_TO_TRACES)
            await self._db.commit()
        except Exception:
            pass
        try:
            await self._db.executescript(_MIGRATION_BACKFILL_TRACES_CONTEXT)
            await self._db.commit()
        except Exception:
            pass
        try:
            await self._db.executescript(_MIGRATION_ADD_SECRET_TO_AGENTS)
            await self._db.commit()
        except Exception:
            pass

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "Database not connected. Call connect() first."
        return self._db

    async def close(self) -> None:
        if self._db:
            await self._db.close()
            self._db = None
