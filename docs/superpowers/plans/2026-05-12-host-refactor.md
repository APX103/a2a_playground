# Host Refactor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor `host/` into a 4-layer architecture (data/core/api/ui) with SQLite persistence, unified tool definitions, separated discovery/proxy, and a capabilities endpoint.

**Architecture:** Horizontal layering — `data/` (SQLite persistence), `core/` (business logic: registry, messaging, tracing), `api/` (HTTP discovery, proxy, MCP), `ui.py` (Gradio). All dependencies flow downward: ui → core → data. Startup wires everything via constructor injection.

**Tech Stack:** Python 3.12, aiosqlite, Starlette, FastMCP, httpx, a2a-sdk, Gradio, Pydantic

---

## File Structure (New Layout)

```
host/
├── __main__.py              # MODIFY — thin async startup
├── config.py                # MODIFY — add database_path to HostConfig
│
├── data/                    # CREATE — persistence layer
│   ├── __init__.py
│   ├── database.py          # SQLite init + connection
│   ├── models.py            # Pydantic data models
│   └── repository.py        # CRUD repos
│
├── core/                    # CREATE — business logic
│   ├── __init__.py
│   ├── registry.py          # Agent registration with retry
│   ├── messaging.py         # Unified A2A messaging + shared tool defs
│   └── tracing.py           # Trace event facade
│
├── api/                     # CREATE — transport layer
│   ├── __init__.py
│   ├── app.py               # Starlette app factory
│   ├── discovery.py         # Discovery + capabilities endpoints
│   ├── proxy.py             # Reverse proxy
│   └── mcp_server.py        # MCP tools (thin wrapper)
│
└── ui.py                    # MODIFY — switch to core layer interfaces

agents/
├── mcp_client.py            # DELETE — dead code
├── helloworld/
│   ├── __main__.py          # MODIFY — update port comment
│   └── agent_executor.py    # MODIFY — remove HOST_TOOLS, use unified tools via host_url
├── bridge/
│   ├── __main__.py          # MODIFY — minimal
│   └── agent_executor.py    # MODIFY — remove RELAY, use function calling
└── claude_code/
    ├── __main__.py          # MODIFY — minimal
    └── agent_executor.py    # MODIFY — update MCP port derivation

start.sh                     # MODIFY — update DISCOVERY_URL to host.port (not +1)
pyproject.toml               # MODIFY — add aiosqlite dependency
```

---

### Task 1: Add aiosqlite dependency and project scaffolding

**Files:**
- Modify: `pyproject.toml:6-16`
- Create: `host/data/__init__.py`
- Create: `host/core/__init__.py`
- Create: `host/api/__init__.py`

- [ ] **Step 1: Add aiosqlite to pyproject.toml dependencies**

In `pyproject.toml`, add `"aiosqlite>=0.20.0"` to the dependencies list after `"httpx>=0.28.0"`.

- [ ] **Step 2: Create package init files**

Create empty `__init__.py` in `host/data/`, `host/core/`, `host/api/`.

```python
# host/data/__init__.py
# host/core/__init__.py
# host/api/__init__.py
```

All three files are empty.

- [ ] **Step 3: Install dependency and verify**

Run: `uv sync`
Expected: Resolves aiosqlite, no errors.

- [ ] **Step 4: Commit**

```bash
git add pyproject.toml uv.lock host/data/__init__.py host/core/__init__.py host/api/__init__.py
git commit -m "chore: add aiosqlite dependency and create layer package dirs"
```

---

### Task 2: Data models (host/data/models.py)

**Files:**
- Create: `host/data/models.py`

- [ ] **Step 1: Create data models**

```python
"""Data models for SQLite persistence."""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel


class AgentRecord(BaseModel):
    name: str
    type: str
    url: str
    port: int
    skills_json: str = "[]"
    status: str = "disconnected"
    connected_at: str | None = None
    agent_card_json: str = "{}"
    error_message: str | None = None


class TaskRecord(BaseModel):
    id: int | None = None
    local_task_id: str
    server_task_id: str | None = None
    agent_name: str
    context_id: str | None = None
    state: str = "PENDING"
    created_at: str | None = None
    updated_at: str | None = None


class MessageRecord(BaseModel):
    id: int | None = None
    task_id: str
    role: str
    content: str
    timestamp: str | None = None


class TraceEvent(BaseModel):
    id: int | None = None
    task_id: str
    timestamp: str | None = None
    event_type: str
    agent_name: str
    target_agent: str | None = None
    data_json: str = "{}"
    duration_ms: int | None = None
```

All timestamp fields use ISO format strings (`datetime.isoformat()`) for simplicity with SQLite text storage.

- [ ] **Step 2: Commit**

```bash
git add host/data/models.py
git commit -m "feat(data): add Pydantic models for agents, tasks, messages, traces"
```

---

### Task 3: Database layer (host/data/database.py)

**Files:**
- Create: `host/data/database.py`

- [ ] **Step 1: Create database module**

```python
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

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "Database not connected. Call connect() first."
        return self._db

    async def close(self) -> None:
        if self._db:
            await self._db.close()
            self._db = None
```

- [ ] **Step 2: Commit**

```bash
git add host/data/database.py
git commit -m "feat(data): add SQLite database with auto-create tables"
```

---

### Task 4: Repository layer (host/data/repository.py)

**Files:**
- Create: `host/data/repository.py`

- [ ] **Step 1: Create repository module**

```python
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
            """INSERT INTO agents (name, type, url, port, skills_json, status, connected_at, agent_card_json, error_message)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(name) DO UPDATE SET
                   type=excluded.type, url=excluded.url, port=excluded.port,
                   skills_json=excluded.skills_json, status=excluded.status,
                   connected_at=excluded.connected_at, agent_card_json=excluded.agent_card_json,
                   error_message=excluded.error_message""",
            (r.name, r.type, r.url, r.port, r.skills_json, r.status,
             r.connected_at, r.agent_card_json, r.error_message),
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

    async def list(self, agent_name: str | None = None, state: str | None = None) -> list[TaskRecord]:
        query = "SELECT * FROM tasks"
        conditions: list[str] = []
        params: list = []
        if agent_name:
            conditions.append("agent_name = ?")
            params.append(agent_name)
        if state:
            conditions.append("state = ?")
            params.append(state)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC"
        cursor = await self._db.db.execute(query, params)
        rows = await cursor.fetchall()
        await cursor.close()
        return [TaskRecord(**dict(r)) for r in rows]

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


class TraceRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def append(self, e: TraceEvent) -> None:
        ts = e.timestamp or datetime.now(timezone.utc).isoformat()
        await self._db.db.execute(
            """INSERT INTO traces (task_id, timestamp, event_type, agent_name, target_agent, data_json, duration_ms)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (e.task_id, ts, e.event_type, e.agent_name, e.target_agent, e.data_json, e.duration_ms),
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
```

- [ ] **Step 2: Commit**

```bash
git add host/data/repository.py
git commit -m "feat(data): add AgentRepo, TaskRepo, MessageRepo, TraceRepo"
```

---

### Task 5: Config update (host/config.py)

**Files:**
- Modify: `host/config.py:52-54`

- [ ] **Step 1: Add database_path to HostConfig**

In `host/config.py`, add `database_path` field to `HostConfig`:

```python
class HostConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.port: int = data.get("port", 7860)
        self.database_path: str = data.get("database_path", "./data/a2a.db")
```

- [ ] **Step 2: Commit**

```bash
git add host/config.py
git commit -m "feat(config): add database_path to HostConfig"
```

---

### Task 6: Tracer (host/core/tracing.py)

**Files:**
- Create: `host/core/tracing.py`

- [ ] **Step 1: Create tracer module**

```python
"""Trace event collection, formatting, and query."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from host.data.models import TraceEvent
from host.data.repository import TraceRepo


class Tracer:
    def __init__(self, trace_repo: TraceRepo) -> None:
        self._repo = trace_repo

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    async def record_send(self, task_id: str, agent_name: str, target: str,
                          message: str, **extra) -> None:
        data = {"message": message}
        data.update(extra)
        await self._repo.append(TraceEvent(
            task_id=task_id, timestamp=self._now(),
            event_type="send", agent_name=agent_name, target_agent=target,
            data_json=json.dumps(data, ensure_ascii=False),
        ))

    async def record_task_created(self, task_id: str, server_task_id: str,
                                  context_id: str) -> None:
        await self._repo.append(TraceEvent(
            task_id=task_id, timestamp=self._now(),
            event_type="task_created", agent_name="",
            data_json=json.dumps({"server_task_id": server_task_id, "context_id": context_id}),
        ))

    async def record_task_update(self, task_id: str, old_state: str,
                                 new_state: str, **extra) -> None:
        data = {"old_state": old_state, "new_state": new_state}
        data.update(extra)
        await self._repo.append(TraceEvent(
            task_id=task_id, timestamp=self._now(),
            event_type="task_update", agent_name="",
            data_json=json.dumps(data, ensure_ascii=False),
        ))

    async def record_artifact(self, task_id: str, part_index: int, text: str) -> None:
        await self._repo.append(TraceEvent(
            task_id=task_id, timestamp=self._now(),
            event_type="artifact", agent_name="",
            data_json=json.dumps({"part_index": part_index, "text": text}, ensure_ascii=False),
        ))

    async def record_response(self, task_id: str, full_text: str, **extra) -> None:
        data = {"full_text": full_text}
        data.update(extra)
        await self._repo.append(TraceEvent(
            task_id=task_id, timestamp=self._now(),
            event_type="response", agent_name="",
            data_json=json.dumps(data, ensure_ascii=False),
        ))

    async def record_error(self, task_id: str, code: str, message: str) -> None:
        await self._repo.append(TraceEvent(
            task_id=task_id, timestamp=self._now(),
            event_type="error", agent_name="",
            data_json=json.dumps({"code": code, "message": message}),
        ))

    async def get_timeline(self, task_id: str) -> list[TraceEvent]:
        return await self._repo.get_by_task(task_id)

    async def get_debug_trace(self, task_id: str) -> str:
        events = await self._repo.get_by_task(task_id)
        if not events:
            return "(no trace yet)"
        lines = []
        for ev in events:
            ts = self._format_time(ev.timestamp)
            data = json.loads(ev.data_json)
            if ev.event_type == "send":
                lines.append(f"[{ts}] SEND: {data.get('text', '')}")
                if data.get("message_id"):
                    lines.append(f"  message_id={data['message_id']} context_id={data.get('context_id')}")
            elif ev.event_type == "task_created":
                lines.append(f"[{ts}] TASK_CREATED: task_id={data.get('server_task_id')} context_id={data.get('context_id')}")
            elif ev.event_type == "task_update":
                line = f"[{ts}] STATE: {data.get('new_state', '?')}"
                if data.get("message"):
                    line += f" | {data['message']}"
                lines.append(line)
                if data.get("task_id"):
                    lines.append(f"  task_id={data['task_id']} context_id={data.get('context_id')}")
            elif ev.event_type == "artifact":
                lines.append(f"[{ts}] ARTIFACT ({data.get('name', '?')}): {data.get('text', '')}")
            elif ev.event_type == "response":
                lines.append(f"[{ts}] RESPONSE ({data.get('source', '?')}): {data.get('full_text', '')}")
            elif ev.event_type == "error":
                lines.append(f"[{ts}] ERROR: {data.get('message', '')}")
        return "\n".join(lines)

    async def get_recent_by_agent(self, agent_name: str, limit: int = 20) -> list[TraceEvent]:
        return await self._repo.get_by_agent(agent_name, limit)

    @staticmethod
    def _format_time(ts: str | None) -> str:
        if not ts:
            return "??:??:??"
        try:
            dt = datetime.fromisoformat(ts)
            return dt.strftime("%H:%M:%S")
        except (ValueError, TypeError):
            return "??:??:??"
```

- [ ] **Step 2: Commit**

```bash
git add host/core/tracing.py
git commit -m "feat(core): add Tracer with event recording and debug formatting"
```

---

### Task 7: Registry (host/core/registry.py)

**Files:**
- Create: `host/core/registry.py`

- [ ] **Step 1: Create registry module**

This replaces `host/agent_manager.py`. It reuses the same A2A SDK classes but adds retry logic and DB persistence.

```python
"""Agent registration, discovery, and lifecycle management."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory

from host.config import AppConfig, InstanceConfig
from host.data.models import AgentRecord
from host.data.repository import AgentRepo


class AgentConnection:
    """Wraps a remote agent's A2A client and card."""

    def __init__(self, card, client) -> None:
        self.card = card
        self.client = client
        self.name = card.name
        interfaces = list(card.supported_interfaces or [])
        self.url = interfaces[0].url if interfaces else ""

    def info_dict(self) -> dict:
        skills = []
        for s in (self.card.skills or []):
            skills.append({
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "tags": list(s.tags or []),
                "examples": list(s.examples or []),
            })
        return {
            "name": self.name,
            "description": self.card.description,
            "url": f"/agent/{self.name}",
            "version": self.card.version,
            "skills": skills,
        }


class Registry:
    """Manages agent connections with retry and DB persistence."""

    MAX_RETRIES = 3
    RETRY_DELAYS = [1.0, 2.0, 4.0]

    def __init__(self, agent_repo: AgentRepo, http_client: httpx.AsyncClient) -> None:
        self._repo = agent_repo
        self._connections: dict[str, AgentConnection] = {}
        self._http_client = http_client
        self._client_config = ClientConfig(
            httpx_client=http_client,
            supported_protocol_bindings=["JSONRPC", "HTTP_JSON"],
        )
        self._client_factory = ClientFactory(self._client_config)

    async def register_from_config(self, config: AppConfig) -> None:
        """Connect all agents from YAML config with retry."""
        for instance in config.instances:
            url = instance.url or f"http://127.0.0.1:{instance.port}"
            for attempt in range(self.MAX_RETRIES):
                try:
                    await self.connect_agent(instance, url)
                    break
                except Exception as e:
                    if attempt < self.MAX_RETRIES - 1:
                        delay = self.RETRY_DELAYS[attempt]
                        print(f"  Retry {attempt + 1}/{self.MAX_RETRIES} for {instance.name}: {e} (next in {delay}s)")
                        await asyncio.sleep(delay)
                    else:
                        print(f"  Failed to connect {instance.name} after {self.MAX_RETRIES} attempts: {e}")
                        await self._repo.upsert(AgentRecord(
                            name=instance.name,
                            type=instance.type,
                            url=url,
                            port=instance.port,
                            skills_json=json.dumps(instance.skills),
                            status="error",
                            error_message=str(e),
                        ))

    async def connect_agent(self, instance: InstanceConfig, url: str) -> AgentConnection:
        """Resolve AgentCard, create A2A client, persist to DB."""
        resolver = A2ACardResolver(self._http_client, url)
        card = await resolver.get_agent_card()
        if card.name in self._connections:
            return self._connections[card.name]
        client = self._client_factory.create(card)
        conn = AgentConnection(card, client)
        self._connections[card.name] = conn

        await self._repo.upsert(AgentRecord(
            name=card.name,
            type=instance.type,
            url=conn.url,
            port=instance.port,
            skills_json=json.dumps(instance.skills),
            status="connected",
            connected_at=datetime.now(timezone.utc).isoformat(),
            agent_card_json=self._card_to_json(card),
        ))
        print(f"Connected to {card.name} at {conn.url}")
        return conn

    async def connect_agent_by_url(self, url: str, name: str | None = None) -> AgentConnection:
        """Connect an agent by URL (for UI manual add)."""
        resolver = A2ACardResolver(self._http_client, url)
        card = await resolver.get_agent_card()
        if card.name in self._connections:
            return self._connections[card.name]
        client = self._client_factory.create(card)
        conn = AgentConnection(card, client)
        self._connections[card.name] = conn

        await self._repo.upsert(AgentRecord(
            name=card.name,
            type=name or "unknown",
            url=conn.url,
            port=0,
            skills_json=json.dumps([]),
            status="connected",
            connected_at=datetime.now(timezone.utc).isoformat(),
            agent_card_json=self._card_to_json(card),
        ))
        return conn

    async def disconnect_agent(self, name: str) -> bool:
        conn = self._connections.pop(name, None)
        if conn:
            try:
                await conn.client.close()
            except Exception:
                pass
        await self._repo.update_status(name, "disconnected")
        return conn is not None

    async def list_agents(self) -> list[AgentRecord]:
        return await self._repo.list()

    async def get_agent(self, name: str) -> AgentRecord | None:
        return await self._repo.get(name)

    def get_client(self, name: str) -> AgentConnection | None:
        return self._connections.get(name)

    async def close(self) -> None:
        for conn in self._connections.values():
            try:
                await conn.client.close()
            except Exception:
                pass
        self._connections.clear()

    @staticmethod
    def _card_to_json(card) -> str:
        """Serialize A2A AgentCard to JSON for storage."""
        skills = []
        for s in (card.skills or []):
            skills.append({
                "id": s.id, "name": s.name, "description": s.description,
                "tags": list(s.tags or []), "examples": list(s.examples or []),
            })
        interfaces = []
        for i in (card.supported_interfaces or []):
            interfaces.append({"url": i.url, "protocol_binding": i.protocol_binding})
        return json.dumps({
            "name": card.name, "description": card.description,
            "version": card.version, "url": getattr(card, "url", ""),
            "skills": skills, "interfaces": interfaces,
        }, ensure_ascii=False)
```

- [ ] **Step 2: Commit**

```bash
git add host/core/registry.py
git commit -m "feat(core): add Registry with retry and DB persistence"
```

---

### Task 8: MessageBus (host/core/messaging.py)

**Files:**
- Create: `host/core/messaging.py`

- [ ] **Step 1: Create messaging module**

This replaces `host/a2a_client.py` and the send logic from `host/chat_handler.py`. It provides unified tool definitions and A2A message handling via the SDK client.

```python
"""Unified A2A messaging with shared tool definitions."""

from __future__ import annotations

import json
import time
import uuid
from typing import AsyncIterator

from a2a.helpers import new_text_message
from a2a.types import Message, Role, SendMessageRequest
from a2a.types.a2a_pb2 import TaskState

from host.core.registry import AgentConnection, Registry
from host.core.tracing import Tracer
from host.data.models import MessageRecord, TaskRecord
from host.data.repository import MessageRepo, TaskRepo


HOST_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_agents",
            "description": "List all available agents and their skills",
            "parameters": {"type": "object", "properties": {}},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "send_to_agent",
            "description": "Send a message to another agent via the host",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_name": {"type": "string", "description": "Target agent name"},
                    "message": {"type": "string", "description": "Message to send"},
                },
                "required": ["agent_name", "message"],
            },
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_agent_info",
            "description": "Get detailed info about a specific agent",
            "parameters": {
                "type": "object",
                "properties": {"agent_name": {"type": "string"}},
                "required": ["agent_name"],
            },
        }
    },
]


class MessageBus:
    def __init__(self, registry: Registry, tracer: Tracer,
                 message_repo: MessageRepo, task_repo: TaskRepo) -> None:
        self._registry = registry
        self._tracer = tracer
        self._msg_repo = message_repo
        self._task_repo = task_repo

    async def create_task(self, agent_name: str) -> TaskRecord:
        task = TaskRecord(local_task_id=str(uuid.uuid4()), agent_name=agent_name)
        await self._task_repo.create(task)
        return await self._task_repo.get(task.local_task_id)

    async def send(self, agent_name: str, target_name: str, text: str,
                   context_id: str | None = None) -> str:
        """Send a message, return the final text response."""
        result_parts: list[str] = []
        async for event in self.send_streaming(agent_name, target_name, text, context_id):
            if event.get("text"):
                result_parts.append(event["text"])
        return "\n".join(result_parts) if result_parts else "(empty)"

    async def send_streaming(self, agent_name: str, target_name: str, text: str,
                             context_id: str | None = None) -> AsyncIterator[dict]:
        """Streaming send. Yields events like {type, text, state, ...}."""
        conn = self._registry.get_client(target_name)
        if conn is None:
            yield {"type": "error", "text": f"Agent '{target_name}' not found"}
            return

        task = await self.create_task(f"{agent_name}->{target_name}")

        message_id = str(uuid.uuid4())
        message = new_text_message(text, role=Role.ROLE_USER)
        message.message_id = message_id
        if context_id:
            message.context_id = context_id
            existing = await self._task_repo.get_by_context(context_id)
            if existing:
                task = existing

        await self._tracer.record_send(
            task.local_task_id, agent_name, target_name, text,
            message_id=message_id, context_id=task.context_id, task_id=task.local_task_id,
        )
        await self._msg_repo.append(MessageRecord(
            task_id=task.local_task_id, role="user", content=text,
        ))

        try:
            request = SendMessageRequest(message=message)
            last_state = None

            async for resp in conn.client.send_message(request):
                which = resp.WhichOneof("payload")

                if which == "message":
                    response_text = self._extract_text(resp.message)
                    await self._msg_repo.append(MessageRecord(
                        task_id=task.local_task_id, role="agent", content=response_text,
                    ))
                    await self._tracer.record_response(
                        task.local_task_id, response_text, source="message",
                    )
                    await self._task_repo.update(task.local_task_id, state="RESPONDED")
                    yield {"type": "response", "text": response_text}
                    return

                elif which == "task":
                    t = resp.task
                    last_state = t.status.state
                    state_name = TaskState.Name(last_state)
                    await self._task_repo.update(
                        task.local_task_id, state=state_name,
                        server_task_id=t.id, context_id=t.context_id,
                    )
                    status_msg = self._extract_task_status_text(t)
                    await self._tracer.record_task_update(
                        task.local_task_id, "", state_name,
                        task_id=t.id, context_id=task.context_id, message=status_msg,
                    )
                    yield {"type": "task_update", "state": state_name, "message": status_msg}

                elif which == "status_update":
                    su = resp.status_update
                    last_state = su.status.state
                    state_name = TaskState.Name(last_state)
                    await self._task_repo.update(
                        task.local_task_id, state=state_name,
                        context_id=su.context_id,
                    )
                    status_msg = ""
                    if su.status and su.status.message:
                        status_msg = self._extract_text(su.status.message)
                    await self._tracer.record_task_update(
                        task.local_task_id, "", state_name,
                        context_id=task.context_id, message=status_msg,
                    )
                    yield {"type": "task_update", "state": state_name, "message": status_msg}

                elif which == "artifact_update":
                    au = resp.artifact_update
                    artifact_text = ""
                    for p in au.artifact.parts:
                        if p.text:
                            artifact_text = p.text
                    await self._tracer.record_artifact(
                        task.local_task_id, 0, artifact_text,
                    )
                    yield {"type": "artifact", "text": artifact_text}

            # No direct message response — use last artifact or status
            final_state = TaskState.Name(last_state) if last_state else "unknown"
            yield {"type": "response", "text": "(empty)", "state": final_state}

        except Exception as e:
            await self._task_repo.update(task.local_task_id, state="ERROR")
            await self._tracer.record_error(task.local_task_id, "EXCEPTION", str(e))
            yield {"type": "error", "text": f"Error: {e}"}

    @staticmethod
    def get_tool_definitions() -> list[dict]:
        return HOST_TOOLS

    @staticmethod
    async def handle_tool_call(tool_name: str, args: dict,
                               host_url: str | None) -> str:
        """Dispatch a tool call using the Host HTTP API.
        Used by agent executors (helloworld, bridge) that run in separate processes."""
        if not host_url:
            return "(no host configured)"

        import httpx
        try:
            async with httpx.AsyncClient(timeout=60.0) as http:
                if tool_name == "list_agents":
                    resp = await http.get(f"{host_url}/api/agents")
                    agents = resp.json()
                    lines = []
                    for a in agents:
                        lines.append(f"- {a['name']}: {a['description']} (URL: {a['url']})")
                    return "\n".join(lines) if lines else "(no agents)"

                elif tool_name == "send_to_agent":
                    return await send_message_to_agent(
                        host_url, args.get("agent_name", ""), args.get("message", "")
                    )

                elif tool_name == "get_agent_info":
                    resp = await http.get(f"{host_url}/api/agents/{args.get('agent_name', '')}")
                    if resp.status_code == 404:
                        return f"Agent '{args.get('agent_name', '')}' not found"
                    return json.dumps(resp.json(), indent=2, ensure_ascii=False)

                return f"Unknown tool: {tool_name}"
        except Exception as e:
            return f"Error calling {tool_name}: {e}"

    @staticmethod
    def _extract_text(message: Message) -> str:
        return "\n".join(p.text for p in message.parts if p.text) or "(empty)"

    @staticmethod
    def _extract_task_status_text(task) -> str:
        parts = []
        if task.status and task.status.message:
            parts = [p.text for p in task.status.message.parts if p.text]
        return "\n".join(parts) if parts else ""


async def send_message_to_agent(host_url: str, agent_name: str, message: str,
                                timeout: float = 120.0) -> str:
    """Standalone helper: send A2A message through Host proxy, return text.

    This is used by agent executors that run in separate processes and
    cannot import core layer directly.
    """
    import json
    req = {
        "jsonrpc": "2.0",
        "id": uuid.uuid4().hex[:12],
        "method": "SendStreamingMessage",
        "params": {
            "message": {"role": "ROLE_USER", "parts": [{"text": message}]},
        },
    }
    url = f"{host_url}/agent/{agent_name}"
    result_text = ""

    import httpx
    async with httpx.AsyncClient(timeout=timeout) as http:
        async with http.stream("POST", url, json=req,
                               headers={"Content-Type": "application/json", "A2A-Version": "1.0"}) as resp:
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                rpc = json.loads(line[5:])
                evt = rpc.get("result", {})

                if "artifactUpdate" in evt:
                    au = evt["artifactUpdate"]
                    text = "".join(p.get("text", "") for p in au.get("artifact", {}).get("parts", []))
                    if text:
                        result_text = text
                elif "statusUpdate" in evt:
                    su = evt["statusUpdate"]
                    text = "".join(p.get("text", "") for p in su.get("status", {}).get("message", {}).get("parts", []))
                    if text:
                        result_text = text
                elif "message" in evt:
                    text = "".join(p.get("text", "") for p in evt["message"].get("parts", []))
                    if text:
                        result_text = text
                elif "task" in evt:
                    t = evt["task"]
                    text = "".join(p.get("text", "") for p in t.get("status", {}).get("message", {}).get("parts", []))
                    if text:
                        result_text = text

    return result_text or "(empty)"
```

- [ ] **Step 2: Commit**

```bash
git add host/core/messaging.py
git commit -m "feat(core): add MessageBus with unified tool definitions and streaming"
```

---

### Task 9: API layer — Discovery (host/api/discovery.py)

**Files:**
- Create: `host/api/discovery.py`

- [ ] **Step 1: Create discovery API module**

This replaces the discovery routes from `host/discovery.py` (without proxy). Adds capabilities and tasks endpoints.

```python
"""Discovery API — pure data query, no proxy logic."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse

from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.repository import TaskRepo


CAPABILITIES = {
    "name": "a2a-playground-host",
    "version": "1.0.0",
    "protocol_version": "a2a-1.0",
    "endpoints": {
        "discovery": {
            "list_agents": "GET /api/agents",
            "get_agent": "GET /api/agents/{name}",
            "get_capabilities": "GET /api/capabilities",
        },
        "messaging": {
            "send_message": "POST /agent/{name}",
            "send_streaming": "POST /agent/{name} (Accept: text/event-stream)",
            "description": "Send A2A JSON-RPC SendMessageRequest to target agent",
        },
        "tracing": {
            "get_task_trace": "GET /api/tasks/{task_id}/trace",
            "list_tasks": "GET /api/tasks",
        },
    },
    "message_format": {
        "request": {
            "method": "POST",
            "content_type": "application/json",
            "body_schema": "A2A JSON-RPC SendMessageRequest (jsonrpc, method, params)",
            "example": {
                "jsonrpc": "2.0",
                "id": "uuid",
                "method": "sendStreamingMessage",
                "params": {
                    "message": {
                        "role": "user",
                        "parts": [{"kind": "text", "text": "hello"}],
                        "contextId": "optional-session-id",
                    }
                },
            },
        },
        "response": {
            "content_type": "text/event-stream",
            "event_types": ["message", "task", "statusUpdate", "artifactUpdate"],
            "description": "SSE stream with A2A protocol payloads",
        },
    },
    "tool_definitions": [
        {
            "type": "function",
            "function": {
                "name": "list_agents",
                "description": "List all available agents and their skills",
                "parameters": {"type": "object", "properties": {}},
            }
        },
        {
            "type": "function",
            "function": {
                "name": "send_to_agent",
                "description": "Send a message to another agent via the host",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_name": {"type": "string", "description": "Target agent name"},
                        "message": {"type": "string", "description": "Message to send"},
                    },
                    "required": ["agent_name", "message"],
                },
            }
        },
        {
            "type": "function",
            "function": {
                "name": "get_agent_info",
                "description": "Get detailed info about a specific agent",
                "parameters": {
                    "type": "object",
                    "properties": {"agent_name": {"type": "string"}},
                    "required": ["agent_name"],
                },
            }
        },
    ],
    "required_headers": {"A2A-Version": "1.0"},
    "authentication": None,
}


def create_discovery_routes(registry: Registry, task_repo: TaskRepo, tracer: Tracer):
    async def list_agents(request: Request):
        agents = await registry.list_agents()
        result = []
        for r in agents:
            result.append({
                "name": r.name,
                "description": "",  # filled from card if available
                "url": f"/agent/{r.name}",
                "status": r.status,
                "type": r.type,
                "skills": json_load(r.skills_json) if r.skills_json else [],
            })
            # Enrich with connection info if connected
            conn = registry.get_client(r.name)
            if conn:
                result[-1]["description"] = conn.card.description
                result[-1]["version"] = conn.card.version
        return JSONResponse(result)

    async def get_agent(request: Request):
        name = request.path_params["name"]
        record = await registry.get_agent(name)
        if record is None:
            return JSONResponse({"error": f"Agent '{name}' not found"}, status_code=404)
        conn = registry.get_client(name)
        info = {
            "name": record.name,
            "description": conn.card.description if conn else "",
            "url": f"/agent/{name}",
            "status": record.status,
            "type": record.type,
            "version": conn.card.version if conn else "",
            "skills": json_load(record.skills_json) if record.skills_json else [],
            "error_message": record.error_message,
        }
        return JSONResponse(info)

    async def get_capabilities(request: Request):
        return JSONResponse(CAPABILITIES)

    async def list_tasks(request: Request):
        agent_name = request.query_params.get("agent_name")
        state = request.query_params.get("state")
        tasks = await task_repo.list(agent_name=agent_name, state=state)
        return JSONResponse([
            {
                "local_task_id": t.local_task_id,
                "display_id": (t.server_task_id or t.local_task_id)[:12],
                "agent_name": t.agent_name,
                "state": t.state,
                "context_id": t.context_id,
                "created_at": t.created_at,
                "updated_at": t.updated_at,
            }
            for t in tasks
        ])

    async def get_task_trace(request: Request):
        task_id = request.path_params["task_id"]
        trace = await tracer.get_debug_trace(task_id)
        return JSONResponse({"task_id": task_id, "trace": trace})

    return [
        ("/api/agents", list_agents, ["GET"]),
        ("/api/agents/{name}", get_agent, ["GET"]),
        ("/api/capabilities", get_capabilities, ["GET"]),
        ("/api/tasks", list_tasks, ["GET"]),
        ("/api/tasks/{task_id}/trace", get_task_trace, ["GET"]),
    ]


def json_load(s: str) -> list | dict:
    import json
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return []
```

- [ ] **Step 2: Commit**

```bash
git add host/api/discovery.py
git commit -m "feat(api): add discovery routes with capabilities and tasks endpoints"
```

---

### Task 10: API layer — Proxy (host/api/proxy.py)

**Files:**
- Create: `host/api/proxy.py`

- [ ] **Step 1: Create proxy module**

Extracted from `host/discovery.py`. Uses shared httpx client.

```python
"""Reverse proxy — forwards requests to agents' real endpoints."""

from __future__ import annotations

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from host.core.registry import Registry


def create_proxy_routes(registry: Registry, http_client: httpx.AsyncClient):
    async def proxy_request(request: Request):
        name = request.path_params["name"]
        path = request.path_params.get("path", "")
        conn = registry.get_client(name)
        if conn is None:
            return JSONResponse({"error": f"Agent '{name}' not found"}, status_code=404)

        target_url = conn.url
        if path:
            target_url = f"{conn.url.rstrip('/')}/{path}"
        if request.query_params:
            target_url += f"?{request.query_params}"

        body = await request.body()

        headers = {}
        for key, value in request.headers.items():
            kl = key.lower()
            if kl not in ("host", "content-length", "connection", "accept-encoding"):
                headers[key] = value
        if "a2a-version" not in headers and "A2A-Version" not in headers:
            headers["A2A-Version"] = "1.0"

        accepts_sse = "text/event-stream" in request.headers.get("accept", "")

        if accepts_sse:
            async with http_client.stream(
                method=request.method, url=target_url,
                headers=headers, content=body, timeout=300.0,
            ) as proxy_resp:
                resp_headers = {
                    k: v for k, v in proxy_resp.headers.items()
                    if k.lower() not in ("transfer-encoding", "content-encoding", "connection")
                }

                async def _stream():
                    async for chunk in proxy_resp.aiter_raw():
                        yield chunk

                return StreamingResponse(
                    _stream(),
                    status_code=proxy_resp.status_code,
                    headers=resp_headers,
                    media_type=proxy_resp.headers.get("content-type"),
                )
        else:
            proxy_resp = await http_client.request(
                method=request.method, url=target_url,
                headers=headers, content=body, timeout=300.0,
            )
            resp_headers = {
                k: v for k, v in proxy_resp.headers.items()
                if k.lower() not in ("transfer-encoding", "content-encoding", "connection")
            }
            return Response(
                content=proxy_resp.content,
                status_code=proxy_resp.status_code,
                headers=resp_headers,
            )

    return [
        ("/{name}/{path:path}", proxy_request),
        ("/{name}", proxy_request),
    ]
```

- [ ] **Step 2: Commit**

```bash
git add host/api/proxy.py
git commit -m "feat(api): add reverse proxy with shared httpx client"
```

---

### Task 11: API layer — App and MCP server (host/api/app.py, host/api/mcp_server.py)

**Files:**
- Create: `host/api/app.py`
- Create: `host/api/mcp_server.py`

- [ ] **Step 1: Create Starlette app factory**

```python
"""Starlette main app — mounts all HTTP routes."""

from __future__ import annotations

import httpx
from starlette.applications import Starlette
from starlette.routing import Mount, Route

from host.api.discovery import create_discovery_routes
from host.api.proxy import create_proxy_routes
from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.repository import TaskRepo


def create_app(
    registry: Registry,
    task_repo: TaskRepo,
    tracer: Tracer,
    http_client: httpx.AsyncClient,
) -> Starlette:
    discovery_routes = create_discovery_routes(registry, task_repo, tracer)
    proxy_routes = create_proxy_routes(registry, http_client)

    api_routes = [
        Route(path, endpoint, methods=methods)
        for path, endpoint, methods in discovery_routes
    ]
    agent_routes = [
        Route(path, endpoint, methods=["*"])
        for path, endpoint in proxy_routes
    ]

    return Starlette(routes=[
        Mount("/api", routes=api_routes),
        Mount("/agent", routes=agent_routes),
    ])
```

- [ ] **Step 2: Create MCP server**

```python
"""MCP compatibility layer — thin wrapper over core layer."""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from host.core.messaging import MessageBus
from host.core.registry import Registry


def create_mcp_server(registry: Registry, message_bus: MessageBus) -> FastMCP:
    mcp = FastMCP("a2a-tools", instructions="Tools for discovering and communicating with A2A agents.")

    @mcp.tool()
    async def list_agents() -> list[dict]:
        """List all connected A2A agents with their info."""
        agents = await registry.list_agents()
        result = []
        for r in agents:
            conn = registry.get_client(r.name)
            result.append({
                "name": r.name,
                "description": conn.card.description if conn else "",
                "url": f"/agent/{r.name}",
                "status": r.status,
                "skills": json.loads(r.skills_json) if r.skills_json else [],
            })
        return result

    @mcp.tool()
    async def send_to_agent(agent_name: str, message: str) -> str:
        """Send a message to a specific A2A agent and return its response.

        Args:
            agent_name: The name of the target agent.
            message: The message to send.
        """
        return await message_bus.send("mcp_client", agent_name, message)

    @mcp.tool()
    async def get_agent_info(agent_name: str) -> dict:
        """Get detailed info about a specific A2A agent, including skills.

        Args:
            agent_name: The name of the agent.
        """
        record = await registry.get_agent(agent_name)
        if record is None:
            return {"error": f"Agent '{agent_name}' not found"}
        conn = registry.get_client(agent_name)
        return {
            "name": record.name,
            "description": conn.card.description if conn else "",
            "url": f"/agent/{agent_name}",
            "status": record.status,
            "type": record.type,
            "skills": json.loads(record.skills_json) if record.skills_json else [],
        }

    @mcp.resource("a2a://agents")
    def agent_list_resource() -> str:
        """List all connected agents as a resource."""
        lines = []
        # Use the sync-safe connection list
        for name, conn in registry._connections.items():
            lines.append(f"- {conn.name}: {conn.card.description} (/agent/{conn.name})")
            for s in (conn.card.skills or []):
                lines.append(f"    * {s.id}: {s.description}")
        return "\n".join(lines) if lines else "(no agents connected)"

    return mcp
```

Note: `delegate_to_agent` and `broadcast_to_agents` are intentionally removed (YAGNI per spec).

- [ ] **Step 3: Commit**

```bash
git add host/api/app.py host/api/mcp_server.py
git commit -m "feat(api): add Starlette app factory and MCP server"
```

---

### Task 12: Rewrite host/__main__.py

**Files:**
- Modify: `host/__main__.py` (full rewrite)

- [ ] **Step 1: Rewrite entry point**

Replace the entire file with async startup using constructor injection:

```python
"""Host entry point — wires layers and starts services."""

from __future__ import annotations

import asyncio
import os
import sys
import threading
from pathlib import Path

import httpx
import uvicorn

from host.api.app import create_app
from host.api.mcp_server import create_mcp_server
from host.config import load_config
from host.core.messaging import MessageBus
from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.database import Database
from host.data.repository import AgentRepo, MessageRepo, TaskRepo, TraceRepo
from host.ui import build_ui


async def _init(config):
    """Initialize all layers and return wired components."""
    # Data layer
    db = Database(config.host.database_path)
    await db.connect()

    agent_repo = AgentRepo(db)
    task_repo = TaskRepo(db)
    message_repo = MessageRepo(db)
    trace_repo = TraceRepo(db)

    # Core layer
    http_client = httpx.AsyncClient(timeout=120.0)
    tracer = Tracer(trace_repo)
    registry = Registry(agent_repo, http_client)
    message_bus = MessageBus(registry, tracer, message_repo, task_repo)

    # Register agents from config
    await registry.register_from_config(config)

    return db, http_client, registry, message_bus, task_repo, tracer


def main() -> None:
    config_path = Path(__file__).resolve().parent.parent / "config.yaml"
    config = load_config(config_path)

    db, http_client, registry, message_bus, task_repo, tracer = (
        asyncio.run(_init(config))
    )

    # Build API app
    api_app = create_app(registry, task_repo, tracer, http_client)
    api_port = config.host.port

    # Build MCP server
    mcp = create_mcp_server(registry, message_bus)
    mcp_port = config.host.port + 1
    mcp_app = mcp.sse_app()

    # Start MCP in background thread
    mcp_thread = threading.Thread(
        target=uvicorn.run,
        args=(mcp_app,),
        kwargs={"host": "127.0.0.1", "port": mcp_port, "log_level": "warning"},
        daemon=True,
    )
    mcp_thread.start()
    print(f"MCP server at http://127.0.0.1:{mcp_port}/sse")

    # Start API server in background thread
    api_thread = threading.Thread(
        target=uvicorn.run,
        args=(api_app,),
        kwargs={"host": "127.0.0.1", "port": api_port, "log_level": "info"},
        daemon=True,
    )
    api_thread.start()
    print(f"API server at http://127.0.0.1:{api_port}/api/agents")
    print(f"Capabilities at http://127.0.0.1:{api_port}/api/capabilities")

    # Build Gradio UI
    real_stdout = os.fdopen(os.dup(1), "w")
    real_stderr = os.fdopen(os.dup(2), "w")
    gradio_port = config.host.port + 2
    gradio_app = build_ui(registry, message_bus, task_repo, message_repo, tracer)
    sys.stdout = os.fdopen(os.dup(1), "w")
    sys.stderr = os.fdopen(os.dup(2), "w")

    # Launch Gradio
    gradio_app.launch(server_name="127.0.0.1", server_port=gradio_port)

    # Cleanup
    asyncio.run(registry.close())
    asyncio.run(db.close())


if __name__ == "__main__":
    main()
```

Key changes:
- `asyncio.run()` instead of deprecated `get_event_loop().run_until_complete()`
- All components created via constructor injection
- API server on `host.port`, MCP on `host.port+1`, Gradio on `host.port+2`

- [ ] **Step 2: Commit**

```bash
git add host/__main__.py
git commit -m "refactor(host): rewrite entry point with async init and constructor injection"
```

---

### Task 13: Rewrite ui.py to use core layer

**Files:**
- Modify: `host/ui.py` (full rewrite)

- [ ] **Step 1: Rewrite UI to use Registry, MessageBus, TaskRepo, Tracer**

The UI keeps the same 4 tabs and layout. Data source switches from `AgentManager` + `ChatHandler` to core layer interfaces.

```python
"""Gradio web UI — 4 tabs for interacting with the A2A playground."""

from __future__ import annotations

import gradio as gr

from host.core.messaging import MessageBus
from host.core.registry import Registry
from host.core.tracing import Tracer
from host.data.models import TaskRecord
from host.data.repository import TaskRepo


def build_ui(
    registry: Registry,
    message_bus: MessageBus,
    task_repo: TaskRepo,
    message_repo: MessageRepo,
    tracer: Tracer,
) -> gr.Blocks:
    with gr.Blocks(title="A2A Playground") as app:

        with gr.Tab("Chat"):
            with gr.Row():
                with gr.Column(scale=1):
                    agent_dropdown = gr.Dropdown(
                        label="Target Agent", choices=[], interactive=True
                    )
                    new_task_btn = gr.Button("New Task", variant="primary", size="sm")
                    refresh_agents_btn = gr.Button("Refresh", size="sm")
                    task_info = gr.Textbox(label="Current Task", interactive=False, lines=1)
                with gr.Column(scale=3):
                    chatbot = gr.Chatbot(height=350)
                    with gr.Row():
                        msg_input = gr.Textbox(
                            label="Message", placeholder="Type a message...", show_label=False, scale=4
                        )
                        send_btn = gr.Button("Send", scale=1)
                    debug_trace = gr.Textbox(label="Debug Trace", lines=15, interactive=False)

        with gr.Tab("Tasks"):
            with gr.Row():
                task_filter = gr.Dropdown(
                    label="Filter by Agent", choices=["All"], interactive=True, scale=1
                )
                refresh_tasks_btn = gr.Button("Refresh", size="sm", scale=0)
            task_table = gr.Dataframe(
                headers=["Task ID", "Agent", "State", "Created", "Context", "Updated"],
                label="All Tasks",
                interactive=False,
            )
            with gr.Row():
                with gr.Column(scale=2):
                    selected_task_trace = gr.Textbox(label="Task Trace", lines=15, interactive=False)
                with gr.Column(scale=1):
                    selected_task_history = gr.Chatbot(label="Task Conversation", height=400)

        with gr.Tab("Agent Management"):
            with gr.Row():
                url_input = gr.Textbox(label="Agent URL", placeholder="http://localhost:10001", scale=3)
                add_btn = gr.Button("Add Agent", variant="primary")
                refresh_agent_table_btn = gr.Button("Refresh", size="sm")
            agent_table = gr.Dataframe(
                headers=["Name", "Status", "Type", "URL", "Skills"],
                label="Registered Agents",
                interactive=False,
            )
            with gr.Row():
                remove_name = gr.Textbox(label="Agent Name to Remove", scale=2)
                remove_btn = gr.Button("Remove", variant="stop")

        with gr.Tab("Agent-to-Agent"):
            with gr.Row():
                src_dropdown = gr.Dropdown(label="Source Agent (from)", choices=[], interactive=True)
                tgt_dropdown = gr.Dropdown(label="Target Agent (to)", choices=[], interactive=True)
            a2a_input = gr.Textbox(label="Message", placeholder="Message from source to target...")
            a2a_send_btn = gr.Button("Send")
            a2a_debug = gr.Textbox(label="Debug Trace", lines=10, interactive=False)

        # --- State ---
        current_task_id = gr.State("")

        # --- Helpers ---
        async def get_agent_choices():
            agents = await registry.list_agents()
            return [a.name for a in agents if a.status == "connected"]

        async def get_agent_table():
            agents = await registry.list_agents()
            rows = []
            for r in agents:
                skills = ", ".join(s.get("id", "") for s in _json_load(r.skills_json))
                rows.append([r.name, r.status, r.type, f"/agent/{r.name}", skills])
            return rows if rows else []

        def update_dropdowns(choices):
            return gr.update(choices=choices, value=choices[0] if choices else None)

        async def get_tasks_table(agent_filter: str = "All"):
            tasks = await task_repo.list()
            if agent_filter and agent_filter != "All":
                tasks = [t for t in tasks if t.agent_name == agent_filter]
            return [
                [
                    (t.server_task_id or t.local_task_id)[:12],
                    t.agent_name,
                    t.state,
                    t.created_at or "",
                    (t.context_id or "")[:12] if t.context_id else "",
                    t.updated_at or "",
                ]
                for t in tasks
            ]

        # --- Chat Tab ---
        async def on_refresh():
            choices = await get_agent_choices()
            return update_dropdowns(choices)

        async def on_new_task(agent_name):
            if not agent_name:
                return "", [], "(no agent selected)"
            task = await message_bus.create_task(agent_name)
            return f"{task.local_task_id[:12]}... (new)", [], "(new task created)"

        async def on_send_chat(agent_name, message, history, tid):
            if not agent_name or not message:
                return history or [], "", tid, "(no agent or message)"

            conn = registry.get_client(agent_name)
            if conn is None:
                return history or [], "", tid, f"Agent '{agent_name}' not connected"

            response = await message_bus.send("user", agent_name, message)

            # Get the latest task for this agent pair to show trace
            tasks = await task_repo.list(agent_name=f"user->{agent_name}")
            trace = "(no trace)"
            new_tid = tid
            if tasks:
                t = tasks[0]
                trace = await tracer.get_debug_trace(t.local_task_id)
                new_tid = f"{t.local_task_id[:12]}... ({t.state})"

            history = history or []
            history.append({"role": "user", "content": message})
            history.append({"role": "assistant", "content": response})

            return history, "", new_tid, trace

        refresh_agents_btn.click(on_refresh, outputs=[agent_dropdown])
        new_task_btn.click(on_new_task, inputs=[agent_dropdown], outputs=[task_info, chatbot, debug_trace])
        send_btn.click(
            on_send_chat,
            inputs=[agent_dropdown, msg_input, chatbot, current_task_id],
            outputs=[chatbot, msg_input, current_task_id, debug_trace],
        )
        msg_input.submit(
            on_send_chat,
            inputs=[agent_dropdown, msg_input, chatbot, current_task_id],
            outputs=[chatbot, msg_input, current_task_id, debug_trace],
        )

        # --- Tasks Tab ---
        async def on_refresh_tasks(agent_filter):
            agents = await get_agent_choices()
            choices = ["All"] + agents
            table = await get_tasks_table(agent_filter or "All")
            return table, gr.update(choices=choices, value=agent_filter or "All")

        async def on_task_table_select(evt: gr.SelectData):
            if evt.index is None:
                return "(select a task)", []
            table = await get_tasks_table()
            if evt.index[0] >= len(table):
                return "(select a task)", []
            short_id = table[evt.index[0]][0]
            # Find the full task by display_id prefix
            tasks = await task_repo.list()
            for t in tasks:
                display = (t.server_task_id or t.local_task_id)[:12]
                if display == short_id:
                    msgs = await message_repo.get_by_task(t.local_task_id)
                    history = [{"role": "user" if m.role == "user" else "assistant", "content": m.content} for m in msgs]
                    trace = await tracer.get_debug_trace(t.local_task_id)
                    return trace, history
            return "(not found)", []

        refresh_tasks_btn.click(on_refresh_tasks, inputs=[task_filter], outputs=[task_table, task_filter])
        task_filter.change(on_refresh_tasks, inputs=[task_filter], outputs=[task_table, task_filter])
        task_table.select(on_task_table_select, outputs=[selected_task_trace, selected_task_history])

        # --- Agent Management ---
        async def on_add_agent(url):
            if not url:
                table = await get_agent_table()
                choices = await get_agent_choices()
                return table, update_dropdowns(choices), update_dropdowns(choices)
            try:
                await registry.connect_agent_by_url(url)
            except Exception as e:
                print(f"Failed to add agent: {e}")
            table = await get_agent_table()
            choices = await get_agent_choices()
            return table, update_dropdowns(choices), update_dropdowns(choices)

        async def on_remove_agent(name):
            if name:
                await registry.disconnect_agent(name)
            table = await get_agent_table()
            choices = await get_agent_choices()
            return table, update_dropdowns(choices), update_dropdowns(choices)

        add_btn.click(
            on_add_agent, inputs=[url_input],
            outputs=[agent_table, agent_dropdown, src_dropdown, tgt_dropdown],
        )
        remove_btn.click(
            on_remove_agent, inputs=[remove_name],
            outputs=[agent_table, agent_dropdown, src_dropdown, tgt_dropdown],
        )
        refresh_agent_table_btn.click(
            lambda: None,  # actual refresh handled by outputs
            outputs=[agent_table, agent_dropdown, src_dropdown, tgt_dropdown],
        )

        # --- Agent-to-Agent ---
        async def on_a2a_send(src_name, tgt_name, message):
            if not src_name or not tgt_name or not message:
                return "(select both agents and type a message)"

            response = await message_bus.send(src_name, tgt_name, message)

            tasks = await task_repo.list(agent_name=f"{src_name}->{tgt_name}")
            trace = "(no trace)"
            if tasks:
                trace = await tracer.get_debug_trace(tasks[0].local_task_id)

            return f"From {src_name} -> {tgt_name}:\n{response}\n\n---\nDebug Trace:\n{trace}"

        a2a_send_btn.click(on_a2a_send, inputs=[src_dropdown, tgt_dropdown, a2a_input], outputs=[a2a_debug])

    return app


def _json_load(s: str) -> list | dict:
    import json
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return []
```

- [ ] **Step 2: Commit**

```bash
git add host/ui.py
git commit -m "refactor(ui): switch to core layer interfaces (Registry, MessageBus, Tracer)"
```

---

### Task 14: Update agent executors — remove duplicated HOST_TOOLS and RELAY

**Files:**
- Modify: `agents/helloworld/agent_executor.py:1-55,69-96`
- Modify: `agents/bridge/agent_executor.py:1-58,82-220`
- Modify: `agents/claude_code/agent_executor.py:25-34`

- [ ] **Step 1: Update helloworld agent_executor.py**

Changes:
1. Remove the `HOST_TOOLS` definition (lines 17-55)
2. Import `MessageBus` from `host.core.messaging` for tool definitions
3. Replace `_call_tool` with `MessageBus.handle_tool_call`

Replace lines 1-55 with:

```python
from __future__ import annotations

import json
import traceback

from openai import AsyncOpenAI

from host.config import InstanceConfig

from a2a.helpers import new_task_from_user_message, new_text_artifact, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types.a2a_pb2 import Role, TaskArtifactUpdateEvent, TaskState, TaskStatus, TaskStatusUpdateEvent
```

Replace lines 58-96 (the `HelloWorldAgent` class) with:

```python
class HelloWorldAgent:
    """Calls an OpenAI-compatible LLM, using Host HTTP API for peer communication."""

    def __init__(self, config: InstanceConfig, host_url: str | None = None) -> None:
        self.client = AsyncOpenAI(
            api_key=config.llm.api_key,
            base_url=config.llm.api_base,
        )
        self.model = config.llm.model
        self.host_url = host_url

    async def invoke(self, messages: list[dict], on_tool_call=None) -> str:
        from host.core.messaging import MessageBus

        tools = MessageBus.get_tool_definitions() if self.host_url else []

        system_msg = {
            "role": "system",
            "content": (
                "You are a helpful AI agent on the A2A platform. "
                "You can communicate with other agents using the provided tools.\n\n"
                "When the user asks you to contact another agent, use the tools. "
                "After getting the peer's response, summarize or relay it to the user."
            ),
        }
        full_messages = [system_msg] + messages

        if not tools:
            return await self._invoke_no_tools(full_messages)

        response = await self.client.chat.completions.create(
            model=self.model,
            messages=full_messages,
            tools=tools,
        )

        max_rounds = 5
        for _ in range(max_rounds):
            choice = response.choices[0]
            if not choice.message.tool_calls:
                return choice.message.content or ""

            full_messages.append(choice.message)

            for tool_call in choice.message.tool_calls:
                fn_name = tool_call.function.name
                try:
                    args = json.loads(tool_call.function.arguments)
                except json.JSONDecodeError:
                    args = {}

                if on_tool_call:
                    await on_tool_call("call", fn_name, args)

                result = await MessageBus.handle_tool_call(fn_name, args, self.host_url)

                if on_tool_call:
                    await on_tool_call("result", fn_name, result)

                full_messages.append({
                    "role": "tool",
                    "content": str(result),
                    "tool_call_id": tool_call.id,
                })

            response = await self.client.chat.completions.create(
                model=self.model,
                messages=full_messages,
                tools=tools,
            )

        return response.choices[0].message.content or "(max tool rounds reached)"

    async def _invoke_no_tools(self, messages: list[dict]) -> str:
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=messages,
        )
        return response.choices[0].message.content or ""
```

The `HelloWorldAgentExecutor` class (lines 166-247) stays the same — no changes needed.

- [ ] **Step 2: Update bridge agent_executor.py**

Changes:
1. Remove `HOST_TOOLS` definition (lines 18-55)
2. Remove `RELAY_PATTERN` and `_relay_message` helper (lines 58, 75-79)
3. Remove `invoke_with_prompt` method (dead code with RELAY regex)
4. Rename `invoke_with_tools` to `invoke` (only invoke method)
5. Use `MessageBus.handle_tool_call` for tool dispatch

Replace lines 1-79 with:

```python
from __future__ import annotations

import json
import traceback

from openai import AsyncOpenAI

from host.config import InstanceConfig

from a2a.helpers import new_task_from_user_message, new_text_artifact, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types.a2a_pb2 import Role, TaskArtifactUpdateEvent, TaskState, TaskStatus, TaskStatusUpdateEvent
```

Replace the entire `BridgeAdapter` class (lines 82-227) with:

```python
class BridgeAdapter:
    def __init__(self, config: InstanceConfig, host_url: str | None = None) -> None:
        self.model = config.raw_llm.get("model") or config.name
        self.host_url = host_url

        oc = config.openclaw
        base_url = oc.url or config.llm.api_base
        headers = {}
        if oc.agent_id and oc.url:
            headers["x-openclaw-agent-id"] = oc.agent_id

        self.client = AsyncOpenAI(
            api_key=config.llm.api_key,
            base_url=base_url,
            default_headers=headers if headers else None,
            timeout=300.0,
        )

    async def invoke(self, messages: list[dict], on_tool_call=None) -> str:
        from host.core.messaging import MessageBus

        tools = MessageBus.get_tool_definitions() if self.host_url else []

        system_msg = {
            "role": "system",
            "content": (
                f'You are "{self.model}", a helpful AI agent on the A2A platform. '
                'You communicate with other agents through Host-provided tools.\n\n'
                'When the user asks you to contact another agent, use the tools. '
                "After getting the peer's response, summarize or relay it to the user.\n\n"
                "Important: ALWAYS call the tools to actually communicate with other agents. "
                "Do NOT fabricate endpoint URLs or claim direct access to peers."
            ),
        }
        full_messages = [system_msg] + messages

        if not tools:
            response = await self.client.chat.completions.create(
                model=self.model, messages=full_messages,
            )
            return response.choices[0].message.content or ""

        response = await self.client.chat.completions.create(
            model=self.model, messages=full_messages, tools=tools,
        )

        max_rounds = 5
        for _ in range(max_rounds):
            choice = response.choices[0]
            if not choice.message.tool_calls:
                return choice.message.content or ""

            full_messages.append(choice.message)

            for tool_call in choice.message.tool_calls:
                fn_name = tool_call.function.name
                try:
                    args = json.loads(tool_call.function.arguments)
                except json.JSONDecodeError:
                    args = {}

                if on_tool_call:
                    await on_tool_call("call", fn_name, args)

                result = await MessageBus.handle_tool_call(fn_name, args, self.host_url)

                if on_tool_call:
                    await on_tool_call("result", fn_name, result)

                full_messages.append({
                    "role": "tool",
                    "content": str(result),
                    "tool_call_id": tool_call.id,
                })

            response = await self.client.chat.completions.create(
                model=self.model, messages=full_messages, tools=tools,
            )

        return response.choices[0].message.content or "(max tool rounds reached)"
```

Replace the `execute` method in `BridgeAgentExecutor` (lines 285-290) — change `adapter.invoke_with_prompt` to `adapter.invoke`:

```python
        try:
            if self.host_url:
                result = await adapter.invoke(
                    self._history[ctx_id],
                    on_tool_call=on_tool_call,
                )
            else:
                result = await adapter._invoke_no_host(self._history[ctx_id])
```

Wait — the adapter no longer has `_invoke_no_host`. Change the else branch to call `invoke` with no host URL (it already handles this):

```python
        try:
            result = await adapter.invoke(
                self._history[ctx_id],
                on_tool_call=on_tool_call,
            )
```

- [ ] **Step 3: Update claude_code agent_executor.py MCP port derivation**

In `agents/claude_code/agent_executor.py`, lines 25-34 — the MCP SSE URL derivation currently does `port + 1` from discovery (which was `host.port + 1`). With the new port layout, discovery is at `host.port` and MCP is at `host.port + 1`.

Since `--host-url` now points to the API server (host.port), MCP is at `host.port + 1`:

```python
        self._mcp_sse_url: str | None = None
        if host_url:
            try:
                from urllib.parse import urlparse
                parsed = urlparse(host_url)
                port = int(parsed.port) + 1  # API is host.port, MCP is host.port + 1
                self._mcp_sse_url = f"http://{parsed.hostname}:{port}/sse"
            except Exception:
                pass
```

This is the same code but the comment is updated. No functional change since the math is identical (`host.port + 1`).

- [ ] **Step 4: Commit**

```bash
git add agents/helloworld/agent_executor.py agents/bridge/agent_executor.py agents/claude_code/agent_executor.py
git commit -m "refactor(agents): remove duplicated HOST_TOOLS, RELAY regex, unify on MessageBus"
```

---

### Task 15: Update start.sh for new port layout

**Files:**
- Modify: `start.sh:7-10`

- [ ] **Step 1: Update start.sh**

The agents' `--host-url` now points to the API server at `host.port` (not `host.port + 1`).

Change `start.sh` — replace lines 7-10:

From:
```bash
HOST_PORT=$(python3 -c "
import yaml
with open('config.yaml') as f:
    print(yaml.safe_load(f).get('host', {}).get('port', 7860))
" 2>/dev/null || echo "7860")
DISCOVERY_PORT=$((HOST_PORT + 1))
DISCOVERY_URL="http://127.0.0.1:${DISCOVERY_PORT}"
```

To:
```bash
HOST_PORT=$(python3 -c "
import yaml
with open('config.yaml') as f:
    print(yaml.safe_load(f).get('host', {}).get('port', 7860))
" 2>/dev/null || echo "7860")
API_URL="http://127.0.0.1:${HOST_PORT}"
```

Also replace all references to `$DISCOVERY_URL` with `$API_URL` (there should be 1-2 references):
- Line ~12: `echo "Host discovery API at ${DISCOVERY_URL}"` → `echo "Host API at ${API_URL}"`
- The `--host-url "$DISCOVERY_URL"` argument → `--host-url "$API_URL"`

- [ ] **Step 2: Commit**

```bash
git add start.sh
git commit -m "fix(start): update host-url to point to API server (host.port)"
```

---

### Task 16: Delete dead code and old files

**Files:**
- Delete: `agents/mcp_client.py`
- Delete: `host/agent_manager.py` (replaced by `host/core/registry.py`)
- Delete: `host/chat_handler.py` (replaced by `host/core/messaging.py` + `host/core/tracing.py`)
- Delete: `host/discovery.py` (replaced by `host/api/discovery.py` + `host/api/proxy.py`)
- Delete: `host/a2a_client.py` (logic moved to `host/core/messaging.py`)

- [ ] **Step 1: Verify no remaining imports of deleted files**

Run: `grep -rn "from host.agent_manager\|from host.chat_handler\|from host.discovery\|from host.a2a_client\|from agents.mcp_client\|import agents.mcp_client" agents/ host/ --include="*.py"`

Expected: No matches. If there are, fix the import before deleting.

- [ ] **Step 2: Delete old files**

```bash
rm agents/mcp_client.py
rm host/agent_manager.py
rm host/chat_handler.py
rm host/discovery.py
rm host/a2a_client.py
```

- [ ] **Step 3: Commit**

```bash
git add -u
git commit -m "refactor: remove old modules replaced by layered architecture"
```

---

### Task 17: Update .gitignore

**Files:**
- Modify: `.gitignore`

- [ ] **Step 1: Add data directory to .gitignore**

The SQLite database should not be committed:

```
__pycache__/
*.pyc
config.yaml
data/
```

- [ ] **Step 2: Commit**

```bash
git add .gitignore
git commit -m "chore: add data/ to .gitignore"
```

---

### Task 18: Integration smoke test

**Files:** None (manual verification)

- [ ] **Step 1: Verify the host starts without import errors**

Run: `uv run python -c "from host.__main__ import main; print('OK')"`
Expected: Prints `OK`

- [ ] **Step 2: Verify agent executors import cleanly**

Run:
```bash
uv run python -c "from agents.helloworld.agent_executor import HelloWorldAgentExecutor; print('helloworld OK')"
uv run python -c "from agents.bridge.agent_executor import BridgeAgentExecutor; print('bridge OK')"
uv run python -c "from agents.claude_code.agent_executor import ClaudeCodeAgentExecutor; print('claude_code OK')"
```
Expected: All three print OK.

- [ ] **Step 3: Verify data layer works**

Run:
```bash
uv run python -c "
import asyncio
from host.data.database import Database
from host.data.repository import AgentRepo, TaskRepo
from host.data.models import AgentRecord

async def test():
    db = Database(':memory:')
    await db.connect()
    repo = AgentRepo(db)
    await repo.upsert(AgentRecord(name='test', type='helloworld', url='http://localhost', port=10001))
    agents = await repo.list()
    assert len(agents) == 1
    assert agents[0].name == 'test'
    await db.close()
    print('Data layer OK')

asyncio.run(test())
"
```
Expected: Prints `Data layer OK`

- [ ] **Step 4: Verify API layer starts**

Run:
```bash
uv run python -c "
import asyncio
from host.data.database import Database
from host.data.repository import AgentRepo, TaskRepo, MessageRepo, TraceRepo
from host.core.tracing import Tracer
from host.core.registry import Registry
from host.core.messaging import MessageBus
from host.api.app import create_app
import httpx

async def test():
    db = Database(':memory:')
    await db.connect()
    http_client = httpx.AsyncClient(timeout=10.0)
    registry = Registry(AgentRepo(db), http_client)
    tracer = Tracer(TraceRepo(db))
    task_repo = TaskRepo(db)
    msg_repo = MessageRepo(db)
    bus = MessageBus(registry, tracer, msg_repo, task_repo)
    app = create_app(registry, task_repo, tracer, http_client)
    assert app is not None
    print('API layer OK')
    await db.close()

asyncio.run(test())
"
```
Expected: Prints `API layer OK`

- [ ] **Step 5: Commit any fixes found during smoke test**

If any issues were found and fixed, commit them.

- [ ] **Step 6: Final commit**

```bash
git add -A
git commit -m "chore: integration smoke test fixes"
```
