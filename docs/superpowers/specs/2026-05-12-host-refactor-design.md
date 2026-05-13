# Host Refactor Design

## Goal

Refactor the `host/` module to resolve tight coupling and incomplete functionality, while preserving existing UI and agent interfaces.

## Decisions Summary

| Decision | Choice |
|----------|--------|
| Priority | Structure + functionality redesigned together |
| Layering | data / core / api / ui (horizontal) |
| Discovery | HTTP API as primary, MCP as optional compatibility layer |
| Persistence | SQLite + aiosqlite |
| Communication | Unified function calling, shared tool definitions |
| Ports | API: `host.port`, MCP: `host.port+1`, Gradio: `host.port+2` |
| Dependency injection | Constructor injection, no global singletons |
| Registration | YAML config + improved connection (retry, error reporting) |
| UI | Keep existing 4 tabs, switch data source to core layer |

## Directory Structure

```
host/
├── __main__.py          # Startup orchestration (thin)
├── config.py            # Config parsing (minimal changes)
│
├── data/                # Data layer — persistence and config
│   ├── __init__.py
│   ├── database.py      # SQLite init, connection management (aiosqlite)
│   ├── models.py        # Pydantic models: AgentRecord, TaskRecord, MessageRecord, TraceEvent
│   └── repository.py    # CRUD: AgentRepo, TaskRepo, MessageRepo, TraceRepo
│
├── core/                # Business logic layer — no transport dependency
│   ├── __init__.py
│   ├── registry.py      # Agent registration, discovery, lifecycle (replaces agent_manager)
│   ├── messaging.py     # A2A message send/receive, unified tool definitions (replaces a2a_client + chat_handler send)
│   └── tracing.py       # Trace event collection, formatting, query (extracted from chat_handler)
│
├── api/                 # API layer — transport protocol adaptation
│   ├── __init__.py
│   ├── app.py           # Starlette main app, mount all HTTP routes
│   ├── discovery.py     # GET /api/agents, GET /api/agents/{name}, GET /api/capabilities
│   ├── proxy.py         # ANY /agent/{name}/{path:path} — reverse proxy (extracted from discovery)
│   └── mcp_server.py    # MCP SSE tools — thin wrapper over core layer
│
└── ui.py                # Gradio UI (4 tabs, reads from core layer only)
```

## Data Layer

### database.py

- Uses `aiosqlite` for async SQLite access
- Auto-creates tables on startup
- Default DB path: `./data/a2a.db` (configurable)
- Single `get_db()` context manager for connection lifecycle

### models.py

#### AgentRecord

| Field | Type | Description |
|-------|------|-------------|
| name | str (PK) | Agent identifier |
| type | str | helloworld / bridge / claude_code |
| url | str | Direct endpoint URL |
| port | int | Agent's listening port |
| skills_json | str | JSON array of skill names |
| status | str | connected / disconnected / error |
| connected_at | datetime | Last successful connection time |
| agent_card_json | str | Full A2A AgentCard as JSON |
| error_message | str | Last error details (when status=error) |

#### TaskRecord

| Field | Type | Description |
|-------|------|-------------|
| id | int (PK, auto) | Internal row ID |
| local_task_id | str | Client-side task ID |
| server_task_id | str | Server-assigned task ID |
| agent_name | str | Agent that owns this task |
| context_id | str | Session binding ID |
| state | str | working / completed / input-required / failed |
| created_at | datetime | Task creation time |
| updated_at | datetime | Last state change time |

#### MessageRecord

| Field | Type | Description |
|-------|------|-------------|
| id | int (PK, auto) | Internal row ID |
| task_id | str (FK) | Associated task |
| role | str | user / agent |
| content | str | Message text content |
| timestamp | datetime | Message time |

#### TraceEvent

| Field | Type | Description |
|-------|------|-------------|
| id | int (PK, auto) | Internal row ID |
| task_id | str (FK) | Associated task |
| timestamp | datetime | Event time |
| event_type | str | send / task_created / task_update / artifact / message / response / error |
| agent_name | str | Initiating agent |
| target_agent | str | Target agent (null for non-send events) |
| data_json | str | JSON payload, content varies by event_type |
| duration_ms | int | Optional duration (proxy layer can record this) |

### Trace Event Data Schemas

| event_type | data_json content |
|------------|-------------------|
| send | `{message, request_headers, target_url}` |
| task_created | `{server_task_id, context_id}` |
| task_update | `{old_state, new_state}` |
| artifact | `{part_index, kind, text}` |
| message | `{role, content}` |
| response | `{full_text}` |
| error | `{code, message}` |

### repository.py

```python
class AgentRepo:
    async def upsert(self, record: AgentRecord) -> None
    async def get(self, name: str) -> AgentRecord | None
    async def list(self, status: str | None = None) -> list[AgentRecord]
    async def update_status(self, name: str, status: str, error: str | None = None) -> None
    async def delete(self, name: str) -> None

class TaskRepo:
    async def create(self, record: TaskRecord) -> int
    async def update(self, local_task_id: str, **fields) -> None
    async def get(self, local_task_id: str) -> TaskRecord | None
    async def list(self, agent_name: str | None = None, state: str | None = None) -> list[TaskRecord]
    async def get_by_context(self, context_id: str) -> TaskRecord | None

class MessageRepo:
    async def append(self, record: MessageRecord) -> None
    async def get_by_task(self, task_id: str) -> list[MessageRecord]

class TraceRepo:
    async def append(self, event: TraceEvent) -> None
    async def get_by_task(self, task_id: str) -> list[TraceEvent]
    async def get_by_agent(self, agent_name: str, limit: int = 20) -> list[TraceEvent]
    async def get_errors(self, since: datetime) -> list[TraceEvent]
```

## Core Layer

### registry.py — Agent Registration & Discovery

Replaces `agent_manager.py`. Manages agent lifecycle with improved connection handling.

```python
class Registry:
    def __init__(self, agent_repo: AgentRepo, http_client: httpx.AsyncClient)

    async def register_from_config(self, config: AppConfig) -> None
        """Connect all agents from YAML config. Retry 3x with exponential backoff.
        Record status/errors in DB for each."""

    async def connect_agent(self, name: str, url: str) -> AgentConnection
        """Resolve AgentCard, create A2A client, upsert to DB.
        Raises ConnectionError on failure."""

    async def disconnect_agent(self, name: str) -> None
        """Close client, update DB status to disconnected."""

    async def list_agents(self) -> list[AgentRecord]
    async def get_agent(self, name: str) -> AgentRecord | None

    def get_client(self, name: str) -> AgentConnection | None
        """Get A2A client for sending messages. Returns None if not connected."""
```

Key improvements over current `agent_manager.py`:
- Connection retry (3 attempts, exponential backoff: 1s, 2s, 4s)
- Error status persisted to DB (current code only prints to stdout)
- Uses shared `httpx.AsyncClient` (connection pooling)
- All state changes written to DB immediately

### messaging.py — Unified Message Handling

Replaces `a2a_client.py` (HTTP helper) and the send logic from `chat_handler.py`.

```python
class MessageBus:
    def __init__(
        self,
        registry: Registry,
        tracer: Tracer,
        message_repo: MessageRepo,
        task_repo: TaskRepo,
    )

    async def send(self, agent_name: str, target_name: str, text: str,
                   context_id: str | None = None) -> TaskRecord
        """Send a message to target agent. Creates task, records trace, persists history.
        Uses A2A SDK client via registry.get_client()."""

    async def send_streaming(self, agent_name: str, target_name: str, text: str,
                             context_id: str | None = None) -> AsyncIterator[TaskEvent]
        """Streaming variant. Yields intermediate events (task_update, artifact, etc)."""

    @staticmethod
    def get_tool_definitions() -> list[dict]
        """Shared HOST_TOOLS definition for all agent types.
        Includes: list_agents, send_to_agent, get_agent_info.
        Single source of truth — no more copy-paste."""

    @staticmethod
    async def handle_tool_call(tool_name: str, tool_args: dict,
                               registry: Registry, message_bus: "MessageBus") -> str
        """Dispatch agent tool calls. Used by helloworld and bridge executors."""
```

Key changes:
- Unified tool definitions (eliminates HOST_TOOLS duplication in helloworld + bridge)
- Removes `<<RELAY:...>>` regex mechanism entirely
- All agent types use function calling with shared tools
- `context_id` handling: when provided, finds existing task; when None, creates new task

### tracing.py — Trace Collection & Query

Extracted from `chat_handler.py`'s debug event tracking.

```python
class Tracer:
    def __init__(self, trace_repo: TraceRepo)

    async def record_send(self, task_id: str, agent_name: str, target: str,
                          message: str, **kwargs) -> None
    async def record_task_created(self, task_id: str, server_task_id: str,
                                  context_id: str) -> None
    async def record_task_update(self, task_id: str, old_state: str,
                                 new_state: str) -> None
    async def record_artifact(self, task_id: str, part_index: int, text: str) -> None
    async def record_response(self, task_id: str, full_text: str) -> None
    async def record_error(self, task_id: str, code: str, message: str) -> None

    async def get_timeline(self, task_id: str) -> list[TraceEvent]
        """Full event list for a task."""

    async def get_debug_trace(self, task_id: str) -> str
        """Format as debug panel text: [HH:MM:SS] [TYPE] data"""

    async def get_recent_by_agent(self, agent_name: str, limit: int = 20) -> list[TraceEvent]
```

`Tracer` is a facade over `TraceRepo` — provides semantic recording methods, converts to generic `TraceEvent` internally.

## API Layer

### app.py — Starlette Main Application

```python
def create_app(registry, message_bus, task_repo, tracer) -> Starlette:
    return Starlette(routes=[
        Mount('/api', routes=[
            Route('/agents', discovery.list_agents),
            Route('/agents/{name}', discovery.get_agent),
            Route('/capabilities', discovery.get_capabilities),
            Route('/tasks', discovery.list_tasks),
            Route('/tasks/{task_id}/trace', discovery.get_task_trace),
        ]),
        Mount('/agent', routes=[
            Route('/{name}/{path:path}', proxy.proxy_request, methods=['*']),
        ]),
    ])
```

### discovery.py — Discovery API

Pure data query, no proxy logic.

| Route | Method | Description |
|-------|--------|-------------|
| `/api/agents` | GET | List all agents with proxy paths |
| `/api/agents/{name}` | GET | Single agent detail (includes AgentCard) |
| `/api/capabilities` | GET | Host capabilities specification |
| `/api/tasks` | GET | List all tasks (filterable by agent_name, state) |
| `/api/tasks/{task_id}/trace` | GET | Get trace timeline for a task |

### GET /api/capabilities Response

```json
{
  "name": "a2a-playground-host",
  "version": "1.0.0",
  "protocol_version": "a2a-1.0",
  "endpoints": {
    "discovery": {
      "list_agents": "GET /api/agents",
      "get_agent": "GET /api/agents/{name}",
      "get_capabilities": "GET /api/capabilities"
    },
    "messaging": {
      "send_message": "POST /agent/{name}",
      "send_streaming": "POST /agent/{name} (Accept: text/event-stream)",
      "description": "Send A2A JSON-RPC SendMessageRequest to target agent"
    },
    "tracing": {
      "get_task_trace": "GET /api/tasks/{task_id}/trace",
      "list_tasks": "GET /api/tasks"
    }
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
            "contextId": "optional-session-id"
          }
        }
      }
    },
    "response": {
      "content_type": "text/event-stream",
      "event_types": ["message", "task", "statusUpdate", "artifactUpdate"],
      "description": "SSE stream with A2A protocol payloads"
    }
  },
  "required_headers": {
    "A2A-Version": "1.0"
  },
  "authentication": null
}
```

This endpoint lets any new agent discover how to interact with the host without prior knowledge.

### proxy.py — Reverse Proxy

Extracted from `discovery.py`. Only handles request forwarding.

```python
async def proxy_request(request: Request):
    """Forward request to target agent's real endpoint."""
    # 1. Extract agent_name and sub-path from URL
    # 2. Lookup agent URL from Registry
    # 3. Detect SSE (Accept: text/event-stream)
    # 4. Forward with shared httpx.AsyncClient (connection pooling)
    # 5. Inject A2A-Version: 1.0 header if missing
    # 6. Record proxy duration to Trace
    # 7. Return 404 with clear error if agent not found
```

Improvements:
- Shared `httpx.AsyncClient` (no more per-request client creation)
- Proxy latency recorded in trace
- Clear 404 response for unknown agents

### mcp_server.py — MCP Compatibility Layer

Thin wrapper over core layer. Only for agents that need MCP (e.g., Claude Code). Users install and configure this themselves.

```python
@mcp.tool()
async def list_agents() -> str: ...

@mcp.tool()
async def send_to_agent(agent_name: str, message: str) -> str: ...

@mcp.tool()
async def get_agent_info(agent_name: str) -> str: ...
```

Removed tools (YAGNI):
- `delegate_to_agent` — identical to `send_to_agent`
- `broadcast_to_agents` — can be added when needed

## UI Layer (ui.py)

Minimal changes. Data source switches from in-memory dicts to core layer:

| Tab | Before | After |
|-----|--------|-------|
| Chat | `ChatHandler.send_message()` | `MessageBus.send_streaming()` |
| Tasks | `ChatHandler._tasks` dict | `TaskRepo.list()` |
| Agent Mgmt | `AgentManager.list_agents()` | `Registry.list_agents()` / `Registry.connect_agent()` / `Registry.disconnect_agent()` |
| A2A | `ChatHandler.send_message()` + `TaskRecord.trace()` | `MessageBus.send()` + `Tracer.get_debug_trace()` |

UI does not access the database directly. All reads go through core layer interfaces.

## Startup Flow (__main__.py)

```python
async def main():
    config = load_config()

    # 1. Data layer
    db = Database(config.database_path)  # default: ./data/a2a.db
    await db.init_tables()

    # 2. Repositories
    agent_repo = AgentRepo(db)
    task_repo = TaskRepo(db)
    message_repo = MessageRepo(db)
    trace_repo = TraceRepo(db)

    # 3. Core layer
    tracer = Tracer(trace_repo)
    registry = Registry(agent_repo, http_client=shared_httpx_client)
    message_bus = MessageBus(registry, tracer, message_repo, task_repo)

    # 4. Register agents from config (with retry)
    await registry.register_from_config(config)

    # 5. API layer
    app = create_app(registry, message_bus, task_repo, tracer)
    mcp_server = create_mcp_server(registry, message_bus)

    # 6. Start services
    await start_api_server(app, config.host.port)
    await start_mcp_server(mcp_server, config.host.port + 1)
    build_and_launch_ui(config, registry, message_bus, task_repo, tracer)
```

Improvements:
- Uses `asyncio.run()` instead of deprecated `get_event_loop().run_until_complete()`
- Dependencies injected via constructors (no global singletons)
- Clear startup sequence with explicit inputs/outputs
- Agent connection errors recorded to DB

## Port Assignment

| Service | Port | Change |
|---------|------|--------|
| Starlette (API + Proxy) | `host.port` (7860) | Was Gradio, now primary HTTP |
| MCP SSE | `host.port + 1` (7861) | Was discovery |
| Gradio UI | `host.port + 2` (7862) | Moved from primary |

## Agent-Side Changes

### Shared tool definitions

Agents no longer define HOST_TOOLS locally. The tool definitions and execution are provided via two mechanisms:

**1. For agents using OpenAI function calling (helloworld, bridge)**:

The tool definitions JSON schema is served at `GET /api/capabilities` and can also be obtained from `GET /api/agents/{name}` (embedded in agent info). Agents read this at startup or hardcode the schema (it's stable).

Tool calls are dispatched by POSTing to the Host proxy:
```
POST /agent/{name}
```
This is the same path as regular A2A messaging — the Host proxy handles it transparently.

**2. For Claude Code agents**:

MCP tools (`list_agents`, `send_to_agent`, `get_agent_info`) are provided by the MCP server. These internally call `MessageBus` methods.

**3. Shared tool schema** (single source of truth in `host/core/messaging.py`):

```python
class MessageBus:
    HOST_TOOLS = [
        {
            "type": "function",
            "function": {
                "name": "list_agents",
                "description": "List all available agents and their skills",
                "parameters": {"type": "object", "properties": {}}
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
                        "message": {"type": "string", "description": "Message to send"}
                    },
                    "required": ["agent_name", "message"]
                }
            }
        },
        {
            "type": "function",
            "function": {
                "name": "get_agent_info",
                "description": "Get detailed info about a specific agent",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_name": {"type": "string"}
                    },
                    "required": ["agent_name"]
                }
            }
        }
    ]
```

This schema is exposed via:
- `/api/capabilities` (in `message_format.tool_definitions`)
- MCP server tool definitions
- Agent executor code reads from config or hardcodes (schema is stable)

### Removed

- `<<RELAY:agent-name:message>>` regex mechanism in bridge executor
- Duplicate HOST_TOOLS definitions in helloworld and bridge executors
- `agents/mcp_client.py` (dead code, no imports)
- `delegate_to_agent` MCP tool (duplicate of `send_to_agent`)
- `broadcast_to_agents` MCP tool (YAGNI)

## Out of Scope

- Gradio UI redesign (keep existing 4 tabs)
- Runtime agent self-registration (YAML-only for now)
- External database support
- Authentication/authorization
- Multi-process architecture
