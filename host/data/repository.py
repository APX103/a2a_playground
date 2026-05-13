"""CRUD repositories for all data models."""

from __future__ import annotations

from datetime import datetime, timezone

from host.data.database import Database
from host.data.models import AgentRecord, MessageRecord, TaskRecord, TraceEvent


class AgentRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def upsert(self, r: AgentRecord) -> None:
        await self._db.db.execute(
            """INSERT INTO agents (name, type, url, port, skills_json, status, connected_at, agent_card_json, error_message, secret)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(name) DO UPDATE SET
                   type=excluded.type, url=excluded.url, port=excluded.port,
                   skills_json=excluded.skills_json, status=excluded.status,
                   connected_at=excluded.connected_at, agent_card_json=excluded.agent_card_json,
                   error_message=excluded.error_message, secret=excluded.secret""",
            (r.name, r.type, r.url, r.port, r.skills_json, r.status,
             r.connected_at, r.agent_card_json, r.error_message, r.secret),
        )
        await self._db.db.commit()

    async def get(self, name: str) -> AgentRecord | None:
        cursor = await self._db.db.execute("SELECT * FROM agents WHERE name = ?", (name,))
        row = await cursor.fetchone()
        await cursor.close()
        return AgentRecord(**dict(row)) if row else None

    async def list(self, status: str | None = None) -> list[AgentRecord]:
        if status:
            cursor = await self._db.db.execute("SELECT * FROM agents WHERE status = ?", (status,))
        else:
            cursor = await self._db.db.execute("SELECT * FROM agents")
        rows = await cursor.fetchall()
        await cursor.close()
        return [AgentRecord(**dict(r)) for r in rows]

    async def update_status(self, name: str, status: str, error: str | None = None) -> None:
        await self._db.db.execute(
            "UPDATE agents SET status = ?, error_message = ? WHERE name = ?",
            (status, error, name),
        )
        await self._db.db.commit()

    async def delete(self, name: str) -> None:
        await self._db.db.execute("DELETE FROM agents WHERE name = ?", (name,))
        await self._db.db.commit()


class TaskRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def create(self, r: TaskRecord) -> int:
        now = datetime.now(timezone.utc).isoformat()
        cursor = await self._db.db.execute(
            """INSERT INTO tasks (local_task_id, server_task_id, agent_name, context_id, state, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (r.local_task_id, r.server_task_id, r.agent_name, r.context_id, r.state, now, now),
        )
        await self._db.db.commit()
        return cursor.lastrowid

    async def update(self, local_task_id: str, **fields) -> None:
        if not fields:
            return
        fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [local_task_id]
        await self._db.db.execute(
            f"UPDATE tasks SET {set_clause} WHERE local_task_id = ?", values
        )
        await self._db.db.commit()

    async def get(self, local_task_id: str) -> TaskRecord | None:
        cursor = await self._db.db.execute("SELECT * FROM tasks WHERE local_task_id = ?", (local_task_id,))
        row = await cursor.fetchone()
        await cursor.close()
        return TaskRecord(**dict(row)) if row else None

    async def list(self, agent_name: str | None = None, state: str | None = None,
                   search: str | None = None, page: int = 1, size: int = 20) -> tuple[list[TaskRecord], int]:
        query = "SELECT * FROM tasks"
        count_query = "SELECT COUNT(*) FROM tasks"
        conditions: list[str] = []
        params: list = []
        if agent_name:
            conditions.append("agent_name = ?")
            params.append(agent_name)
        if state:
            conditions.append("state = ?")
            params.append(state)
        if search:
            conditions.append("(local_task_id LIKE ? OR server_task_id LIKE ? OR context_id LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like])
        if conditions:
            where = " WHERE " + " AND ".join(conditions)
            query += where
            count_query += where
        cursor = await self._db.db.execute(count_query, params)
        row = await cursor.fetchone()
        total = row[0] if row else 0
        await cursor.close()
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        cursor = await self._db.db.execute(query, params + [size, (page - 1) * size])
        rows = await cursor.fetchall()
        await cursor.close()
        return [TaskRecord(**dict(r)) for r in rows], total

    async def get_by_context(self, context_id: str) -> TaskRecord | None:
        cursor = await self._db.db.execute(
            "SELECT * FROM tasks WHERE context_id = ? ORDER BY updated_at DESC LIMIT 1", (context_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        return TaskRecord(**dict(row)) if row else None


class MessageRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def append(self, r: MessageRecord) -> None:
        ts = r.timestamp or datetime.now(timezone.utc).isoformat()
        await self._db.db.execute(
            "INSERT INTO messages (task_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            (r.task_id, r.role, r.content, ts),
        )
        await self._db.db.commit()

    async def get_by_task(self, task_id: str) -> list[MessageRecord]:
        cursor = await self._db.db.execute(
            "SELECT * FROM messages WHERE task_id = ? ORDER BY timestamp", (task_id,)
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [MessageRecord(**dict(r)) for r in rows]

    async def get_by_context(self, context_id: str) -> list[MessageRecord]:
        cursor = await self._db.db.execute(
            """SELECT m.* FROM messages m
               JOIN tasks t ON m.task_id = t.local_task_id
               WHERE t.context_id = ?
               ORDER BY m.timestamp""",
            (context_id,),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [MessageRecord(**dict(r)) for r in rows]


class TraceRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def append(self, e: TraceEvent) -> None:
        ts = e.timestamp or datetime.now(timezone.utc).isoformat()
        await self._db.db.execute(
            """INSERT INTO traces (task_id, context_id, timestamp, event_type, agent_name, target_agent, data_json, duration_ms)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (e.task_id, e.context_id, ts, e.event_type, e.agent_name, e.target_agent, e.data_json, e.duration_ms),
        )
        await self._db.db.commit()

    async def get_by_task(self, task_id: str) -> list[TraceEvent]:
        cursor = await self._db.db.execute(
            "SELECT * FROM traces WHERE task_id = ? ORDER BY timestamp", (task_id,)
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [TraceEvent(**dict(r)) for r in rows]

    async def get_by_agent(self, agent_name: str, limit: int = 20) -> list[TraceEvent]:
        cursor = await self._db.db.execute(
            "SELECT * FROM traces WHERE agent_name = ? ORDER BY timestamp DESC LIMIT ?", (agent_name, limit)
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [TraceEvent(**dict(r)) for r in rows]

    async def get_errors(self, since: str) -> list[TraceEvent]:
        cursor = await self._db.db.execute(
            "SELECT * FROM traces WHERE event_type = 'error' AND timestamp >= ? ORDER BY timestamp DESC", (since,)
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [TraceEvent(**dict(r)) for r in rows]

    async def get_by_context(self, context_id: str) -> list[TraceEvent]:
        cursor = await self._db.db.execute(
            "SELECT * FROM traces WHERE context_id = ? ORDER BY timestamp", (context_id,)
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [TraceEvent(**dict(r)) for r in rows]
