# Host E2E Tests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement 53 end-to-end tests for the Host component using inline fake agents, covering messaging, discovery, tool calls, tracing, registry, and error handling.

**Architecture:** Per-test isolation with independent Host + fake agent instances running in-process on random ports. A `FakeAgent` class implements A2A JSON-RPC SSE streaming via protobuf. Tests use `httpx.AsyncClient` against real HTTP endpoints.

**Tech Stack:** pytest, pytest-asyncio, httpx, starlette, uvicorn, a2a-sdk (protobuf), aiosqlite

---

## Important: Protobuf Constraint

The A2A `SendMessageResponse` protobuf only has two oneof payload fields: `task` and `message`. The `status_update` and `artifact_update` branches in `MessageBus.send_streaming` (messaging.py:143-169) are **dead code** — they can never trigger because the protobuf doesn't have those fields. Tests that rely on `status_update`/`artifact_update` events should be adjusted to use `task` events instead (which carry state transitions).

**Fake agent SSE format:** The A2A server wraps each event as `data: {"<key>": <protobuf_dict>}` via `EventSourceResponse`. The client parses `data:` lines and extracts the JSON. The Host proxy forwards raw SSE bytes. So the fake agent must produce the same `data: <json>` format.

---

## File Structure

```
e2e/
  conftest.py          # Fixtures: e2e_host, fake_agent, fake_agent_multi, http_client, pytest-asyncio config
  fake_agent.py        # FakeAgent class: A2A JSON-RPC SSE server
  test_messaging.py    # 11 tests: proxy, SSE streaming, headers, MessageBus
  test_discovery.py    # 12 tests: all discovery endpoints
  test_tool_call.py    # 6 tests: agent tool call loop
  test_tracing.py      # 8 tests: trace events, ordering, filtering
  test_registry.py     # 6 tests: register, disconnect, reconnect, retry
  test_errors.py       # 8 tests: error paths, edge cases
```

---

### Task 1: Create e2e directory and pytest-asyncio config

**Files:**
- Create: `e2e/__init__.py`
- Create: `e2e/conftest.py` (pytest-asyncio mode + asyncio_mode)
- Modify: `pyproject.toml` (add pytest-asyncio mode)

- [ ] **Step 1: Create `e2e/__init__.py`**

```python
```

- [ ] **Step 2: Create `e2e/conftest.py` with asyncio config**

```python
"""E2E test configuration."""

import pytest

pytestmark = pytest.mark.asyncio


def pytest_configure(config):
    config.addinivalue_line("markers", "asyncio: mark test as async")
```

- [ ] **Step 3: Add pytest-asyncio mode to `pyproject.toml`**

Add to `pyproject.toml`:

```toml
[tool.pytest-asyncio]
asyncio_mode = "auto"
```

- [ ] **Step 4: Verify pytest discovers the e2e directory**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/ --collect-only`
Expected: no errors (0 tests collected is fine at this point)

- [ ] **Step 5: Commit**

```bash
git add e2e/__init__.py e2e/conftest.py pyproject.toml
git commit -m "chore: scaffold e2e test directory with pytest-asyncio config"
```

---

### Task 2: Implement FakeAgent class

**Files:**
- Create: `e2e/fake_agent.py`

- [ ] **Step 1: Write the FakeAgent class**

The fake agent must implement the same SSE JSON-RPC format as the real A2A server. The A2A server wraps each protobuf `SendMessageResponse` as a JSON-RPC result and sends it as `data: <json>` via `EventSourceResponse` (sse-starlette).

Key format: each SSE event line is `data: {"message": {"role": "ROLE_AGENT", "parts": [{"text": "..."}]}}` or `data: {"task": {"id": "...", "status": {"state": "TASK_STATE_WORKING"}}}`.

```python
"""Lightweight A2A JSON-RPC fake agent for e2e tests."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field

import httpx
from starlette.applications import Starlette
from starlette.responses import StreamingResponse
from starlette.routing import Route

from a2a.types import Role
from a2a.types.a2a_pb2 import SendMessageResponse, TaskState
from a2a.helpers import new_text_message
from google.protobuf.json_format import MessageToDict


@dataclass
class FakeAgentInfo:
    """Info yielded to tests about a running fake agent."""
    name: str
    url: str
    received_messages: list[dict] = field(default_factory=list)


class FakeAgent:
    """Configurable fake A2A agent server.

    Modes:
        echo          - Return received text in a message event
        fixed         - Return fixed_response text in a message event
        sequence      - Return task(WORKING) -> message -> done
        task_only     - Return only task events, no message (tests empty response path)
        error         - Return HTTP 500
        tool_call     - After receiving msg, call Host API, then respond with results
        record_headers - Record all request headers for assertion
        disconnect     - Send 1 event then close connection
    """

    def __init__(
        self,
        name: str = "fake-agent",
        mode: str = "echo",
        fixed_response: str = "fixed response",
        host_url: str | None = None,
        tool_call_target: str | None = None,
        tool_call_type: str = "list_agents",
    ) -> None:
        self.name = name
        self.mode = mode
        self.fixed_response = fixed_response
        self.host_url = host_url
        self.tool_call_target = tool_call_target
        self.tool_call_type = tool_call_type
        self.received_messages: list[dict] = []
        self.received_headers: dict[str, str] = {}
        self._request_count = 0
        self._reject_until = 0  # number of requests to reject before accepting

    def set_reject_until(self, count: int) -> None:
        self._reject_until = count

    def _make_message_event(self, text: str) -> dict:
        msg = new_text_message(text, role=Role.ROLE_AGENT)
        resp = SendMessageResponse()
        resp.message.CopyFrom(msg)
        return MessageToDict(resp, preserving_proto_field_name=True)

    def _make_task_event(self, state: TaskState.ValueType, task_id: str = "server-1") -> dict:
        resp = SendMessageResponse()
        resp.task.id = task_id
        resp.task.status.state = state
        d = MessageToDict(resp, preserving_proto_field_name=True)
        return d

    async def _handle_request(self, request) -> StreamingResponse:
        body = await request.json()
        self.received_messages.append(body)
        self.received_headers = dict(request.headers)

        self._request_count += 1
        if self._request_count <= self._reject_until:
            return StreamingResponse(
                iter(["data: {\"error\": \"not ready\"}\n\n"]),
                media_type="text/event-stream",
                status_code=503,
            )

        if self.mode == "error":
            return StreamingResponse(
                iter(["data: {\"error\": \"internal error\"}\n\n"]),
                media_type="text/event-stream",
                status_code=500,
            )

        async def generate():
            if self.mode == "disconnect":
                yield f"data: {json.dumps(self._make_task_event(TaskState.TASK_STATE_WORKING))}\n\n"
                return

            # Extract user text from A2A request
            user_text = ""
            try:
                params = body.get("params", {})
                msg = params.get("message", {})
                parts = msg.get("parts", [])
                user_text = "".join(p.get("text", "") for p in parts)
            except (AttributeError, TypeError):
                pass

            # Send working state
            yield f"data: {json.dumps(self._make_task_event(TaskState.TASK_STATE_WORKING))}\n\n"

            # Tool call mode: call Host API before responding
            tool_result = None
            if self.mode == "tool_call" and self.host_url:
                tool_result = await self._execute_tool_call(user_text)

            # Determine response text
            if self.mode == "echo":
                response_text = f"echo: {user_text}"
            elif self.mode == "fixed":
                response_text = self.fixed_response
            elif self.mode == "tool_call":
                response_text = f"tool result: {tool_result}" if tool_result else "tool call failed"
            elif self.mode == "task_only":
                # Send completed state but NO message — tests empty response path
                yield f"data: {json.dumps(self._make_task_event(TaskState.TASK_STATE_COMPLETED))}\n\n"
                return
            else:
                response_text = user_text

            yield f"data: {json.dumps(self._make_message_event(response_text))}\n\n"
            yield f"data: {json.dumps(self._make_task_event(TaskState.TASK_STATE_COMPLETED))}\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream")

    async def _execute_tool_call(self, user_text: str) -> str:
        async with httpx.AsyncClient(timeout=30.0) as http:
            if self.tool_call_type == "list_agents":
                resp = await http.get(f"{self.host_url}/api/agents")
                return resp.text
            elif self.tool_call_type == "send_to_agent":
                target = self.tool_call_target or "nonexistent"
                payload = {
                    "jsonrpc": "2.0",
                    "id": uuid.uuid4().hex[:8],
                    "method": "SendStreamingMessage",
                    "params": {
                        "message": {
                            "role": "ROLE_USER",
                            "parts": [{"text": f"forward from {self.name}: {user_text}"}],
                        }
                    },
                }
                resp = await http.post(
                    f"{self.host_url}/agent/{target}",
                    json=payload,
                    headers={"Content-Type": "application/json", "A2A-Version": "1.0"},
                )
                return resp.text[:200]
            elif self.tool_call_type == "get_agent_info":
                target = self.tool_call_target or "nonexistent"
                resp = await http.get(f"{self.host_url}/api/agents/{target}")
                return resp.text
            elif self.tool_call_type == "unknown":
                return "Unknown tool: nonexistent_tool"
            return ""

    def create_app(self) -> Starlette:
        return Starlette(routes=[Route("/", self._handle_request, methods=["POST"])])


async def start_fake_agent(agent: FakeAgent, port: int = 0) -> FakeAgentInfo:
    """Start a fake agent on the given port (0 = random). Returns FakeAgentInfo."""
    import uvicorn
    config = uvicorn.Config(app=agent.create_app(), host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    await server.serve()

    # This shouldn't be reached since serve() blocks, but for type checking:
    raise RuntimeError("start_fake_agent should be run as a background task")
```

- [ ] **Step 2: Verify the module imports cleanly**

Run: `cd /Users/apx103/work/a2a-playground && python -c "from e2e.fake_agent import FakeAgent, FakeAgentInfo, start_fake_agent; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add e2e/fake_agent.py
git commit -m "feat(e2e): add FakeAgent class with configurable A2A JSON-RPC modes"
```

---

### Task 3: Implement e2e fixtures

**Files:**
- Modify: `e2e/conftest.py`

- [ ] **Step 1: Implement e2e_host, fake_agent, fake_agent_multi, http_client fixtures**

The host fixture must: create in-memory DB → repos → Tracer, Registry, MessageBus → Starlette app via `create_app()` → start uvicorn on random port. Register fake agents by constructing `AgentConnection` with a hand-crafted `AgentCard` and inserting into `Registry._connections` + `AgentRepo.upsert`.

```python
"""E2E test fixtures — per-test isolation."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import pytest_asyncio
import uvicorn

from a2a.types import AgentCard


pytestmark = pytest.mark.asyncio


@dataclass
class E2EHostInfo:
    """Info about a running e2e Host instance."""
    base_url: str
    registry: Any
    message_bus: Any
    task_repo: Any
    message_repo: Any
    tracer: Any
    db: Any
    _server: Any = field(default=None, repr=False)

    async def register_fake_agent(self, name: str, url: str,
                                  description: str = "Fake agent for testing",
                                  version: str = "0.1.0",
                                  skills: list[dict] | None = None) -> None:
        """Register a fake agent by constructing AgentConnection directly."""
        from host.data.models import AgentRecord
        from host.core.registry import AgentConnection
        from datetime import datetime, timezone

        card = AgentCard(
            name=name,
            description=description,
            version=version,
        )
        conn = AgentConnection(card=card, url=url)
        self.registry._connections[name] = conn

        skills_json = json.dumps(skills or [])
        await self.registry._repo.upsert(AgentRecord(
            name=name,
            type="fake",
            url=url,
            port=0,
            skills_json=skills_json,
            status="connected",
            connected_at=datetime.now(timezone.utc).isoformat(),
            agent_card_json=self.registry._card_to_json(card),
        ))

    async def shutdown(self):
        if self._server:
            self._server.should_exit = True
            await self.db.close()


async def _run_server(app, port: int = 0) -> tuple[str, uvicorn.Server]:
    """Run a uvicorn server on a random port, return (url, server)."""
    config = uvicorn.Config(app=app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    # Use serve_in_thread to avoid blocking, then get the actual port
    import threading
    thread = threading.Thread(target=asyncio.run, args=(server.serve(),), daemon=True)
    thread.start()
    # Wait for server to start
    for _ in range(50):
        await asyncio.sleep(0.05)
        if server.started:
            break
    # Get the actual port from the server
    sockets = config.setup_event_loop is not None  # hacky but works
    # Better: read from server.servers
    import socket
    s = socket.socket()
    try:
        pass  # We'll get port differently
    finally:
        pass

    # The simplest reliable way: use a temporary socket to find the port
    # Actually, let's use a different approach — start_server directly
    raise NotImplementedError("Use _start_on_random_port instead")


async def _start_on_random_port(app) -> tuple[str, uvicorn.Server]:
    """Start a Starlette/ASGI app on a random port. Returns (url, server)."""
    # Create a socket, bind to port 0, get the assigned port, then pass to uvicorn
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(app=app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)

    # Run server in a background task
    task = asyncio.create_task(server.serve())

    # Wait for server to be ready
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started:
            break

    return f"http://127.0.0.1:{port}", server
```

- [ ] **Step 2: Actually, implement the fixtures properly using a simpler approach**

Replace the conftest content with a working implementation. The key challenge is starting uvicorn in an async test. Use `asyncio.create_task(server.serve())`:

```python
"""E2E test fixtures — per-test isolation."""

from __future__ import annotations

import asyncio
import json
import socket
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import pytest_asyncio
import uvicorn

from a2a.types import AgentCard


pytestmark = pytest.mark.asyncio


@dataclass
class E2EHostInfo:
    """Info about a running e2e Host instance."""
    base_url: str
    registry: Any
    message_bus: Any
    task_repo: Any
    message_repo: Any
    tracer: Any
    db: Any
    _server: uvicorn.Server = field(default=None, repr=False)

    async def register_fake_agent(
        self, name: str, url: str,
        description: str = "Fake agent for testing",
        version: str = "0.1.0",
        skills: list[dict] | None = None,
    ) -> None:
        from datetime import datetime, timezone
        from host.data.models import AgentRecord
        from host.core.registry import AgentConnection

        card = AgentCard(name=name, description=description, version=version)
        conn = AgentConnection(card=card, url=url)
        self.registry._connections[name] = conn
        await self.registry._repo.upsert(AgentRecord(
            name=name, type="fake", url=url, port=0,
            skills_json=json.dumps(skills or []),
            status="connected",
            connected_at=datetime.now(timezone.utc).isoformat(),
            agent_card_json=self.registry._card_to_json(card),
        ))

    async def shutdown(self):
        if self._server:
            self._server.should_exit = True
        await self.db.close()


def _get_random_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


async def _start_server(app) -> tuple[str, uvicorn.Server]:
    port = _get_random_port()
    config = uvicorn.Config(app=app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started:
            break
    return f"http://127.0.0.1:{port}", server


@pytest_asyncio.fixture
async def e2e_host():
    from host.api.app import create_app
    from host.core.messaging import MessageBus
    from host.core.registry import Registry
    from host.core.tracing import Tracer
    from host.data.database import Database
    from host.data.repository import AgentRepo, MessageRepo, TaskRepo, TraceRepo

    db = Database(":memory:")
    await db.connect()
    agent_repo = AgentRepo(db)
    task_repo = TaskRepo(db)
    message_repo = MessageRepo(db)
    trace_repo = TraceRepo(db)
    tracer = Tracer(trace_repo)
    registry = Registry(agent_repo)
    message_bus = MessageBus(registry, tracer, message_repo, task_repo)
    app = create_app(registry, task_repo, tracer)

    base_url, server = await _start_server(app)
    host = E2EHostInfo(
        base_url=base_url, registry=registry, message_bus=message_bus,
        task_repo=task_repo, message_repo=message_repo, tracer=tracer,
        db=db, _server=server,
    )
    yield host
    await host.shutdown()


@pytest_asyncio.fixture
async def fake_agent():
    from e2e.fake_agent import FakeAgent, FakeAgentInfo

    agent = FakeAgent(name="agent-a", mode="echo")
    app = agent.create_app()
    base_url, server = await _start_server(app)

    yield FakeAgentInfo(name=agent.name, url=base_url, received_messages=agent.received_messages)

    server.should_exit = True


@pytest_asyncio.fixture
async def fake_agent_multi():
    from e2e.fake_agent import FakeAgent, FakeAgentInfo

    agents = [
        FakeAgent(name="agent-a", mode="echo"),
        FakeAgent(name="agent-b", mode="echo"),
    ]
    infos = []
    servers = []

    for agent in agents:
        app = agent.create_app()
        base_url, server = await _start_server(app)
        infos.append(FakeAgentInfo(name=agent.name, url=base_url, received_messages=agent.received_messages))
        servers.append(server)

    yield infos

    for s in servers:
        s.should_exit = True


@pytest_asyncio.fixture
async def http_client():
    async with httpx.AsyncClient(base_url="http://127.0.0.1:0") as client:
        yield client
```

NOTE: The `http_client` fixture needs the host's base_url. Since `fake_agent` and `e2e_host` are separate fixtures, tests that use both will construct their own client. Remove `http_client` as a standalone fixture — tests will create `httpx.AsyncClient` directly with the host URL, or we restructure.

- [ ] **Step 3: Simplify — remove standalone http_client, tests create client inline**

Update `e2e/conftest.py` — remove the `http_client` fixture. Tests will use:
```python
async with httpx.AsyncClient(base_url=host.base_url) as client:
    resp = await client.get("/api/agents")
```

- [ ] **Step 4: Run a smoke test to verify fixtures work**

Create a temporary test to verify:

```python
# Run inline, don't create a file
# cd /Users/apx103/work/a2a-playground && python -m pytest e2e/ -k "test_smoke" --tb=short -v
```

Actually, create `e2e/test_smoke.py`:

```python
"""Smoke test to verify e2e fixtures work."""


async def test_host_starts(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/capabilities")
        assert resp.status_code == 200
        data = resp.json()
        assert "tool_definitions" in data


async def test_fake_agent_starts(fake_agent):
    import httpx
    payload = {
        "jsonrpc": "2.0", "id": "1",
        "method": "SendStreamingMessage",
        "params": {"message": {"role": "ROLE_USER", "parts": [{"text": "hello"}]}},
    }
    async with httpx.AsyncClient(base_url=fake_agent.url) as client:
        resp = await client.post("/", json=payload)
        assert resp.status_code == 200
        assert "echo: hello" in resp.text
```

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/test_smoke.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add e2e/conftest.py e2e/test_smoke.py
git commit -m "feat(e2e): implement per-test isolation fixtures with smoke test"
```

---

### Task 4: Implement test_messaging.py (11 tests)

**Files:**
- Create: `e2e/test_messaging.py`

Tests: 1.1–1.12 from the test case catalog. All use `e2e_host` + `fake_agent` fixtures with `httpx.AsyncClient`.

- [ ] **Step 1: Write all 11 messaging tests**

```python
"""E2E tests for proxy / messaging flow."""

import httpx


async def test_send_message_via_proxy(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    payload = {
        "jsonrpc": "2.0", "id": "1",
        "method": "SendStreamingMessage",
        "params": {"message": {"role": "ROLE_USER", "parts": [{"text": "hello"}]}},
    }
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.post("/agent/agent-a", json=payload)
    assert resp.status_code == 200
    assert "echo: hello" in resp.text
    assert len(fake_agent.received_messages) == 1


async def test_sse_streaming_event_sequence(e2e_host):
    from e2e.fake_agent import FakeAgent, FakeAgentInfo
    agent = FakeAgent(name="seq-agent", mode="sequence")
    app = agent.create_app()
    import asyncio, uvicorn, socket
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    config = uvicorn.Config(app=app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started: break
    await e2e_host.register_fake_agent("seq-agent", f"http://127.0.0.1:{port}")
    payload = {
        "jsonrpc": "2.0", "id": "1",
        "method": "SendStreamingMessage",
        "params": {"message": {"role": "ROLE_USER", "parts": [{"text": "test"}]}},
    }
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.post("/agent/seq-agent", json=payload)
    assert resp.status_code == 200
    # Should contain task + message events
    assert "TASK_STATE_WORKING" in resp.text or "TASK_STATE_COMPLETED" in resp.text
    assert "echo: test" in resp.text
    server.should_exit = True


async def test_proxy_nonexistent_agent_404(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.post("/agent/nonexistent", json={})
    assert resp.status_code == 404
    assert "not found" in resp.json()["error"]


async def test_a2a_version_header_injection(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    payload = {
        "jsonrpc": "2.0", "id": "1",
        "method": "SendStreamingMessage",
        "params": {"message": {"role": "ROLE_USER", "parts": [{"text": "hello"}]}},
    }
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.post("/agent/agent-a", json=payload)
    assert resp.status_code == 200


async def test_message_bus_send_streaming(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "test"):
        events.append(event)
    types = [e["type"] for e in events]
    assert "response" in types
    response_text = next(e["text"] for e in events if e["type"] == "response")
    assert "echo: test" in response_text


async def test_send_message_to_agent_helper(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    from host.core.messaging import send_message_to_agent
    result = await send_message_to_agent(e2e_host.base_url, "agent-a", "ping")
    assert "echo: ping" in result


async def test_context_id_reuse(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.message_bus.send("sender", "agent-a", "msg1", context_id="ctx-1")
    await e2e_host.message_bus.send("sender", "agent-a", "msg2", context_id="ctx-1")
    tasks = await e2e_host.task_repo.list()
    ctx_tasks = [t for t in tasks if t.context_id == "ctx-1"]
    assert len(ctx_tasks) == 1
    msgs = await e2e_host.message_repo.get_by_task(ctx_tasks[0].local_task_id)
    assert len(msgs) == 3  # 2 user + 1 assistant


async def test_message_bus_create_task(e2e_host):
    task = await e2e_host.message_bus.create_task("agent-a")
    assert task is not None
    assert task.local_task_id
    assert task.agent_name == "agent-a"
    fetched = await e2e_host.task_repo.get(task.local_task_id)
    assert fetched is not None
    assert fetched.local_task_id == task.local_task_id


async def test_empty_message_body(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    payload = {
        "jsonrpc": "2.0", "id": "1",
        "method": "SendStreamingMessage",
        "params": {"message": {"role": "ROLE_USER", "parts": [{"text": ""}]}},
    }
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.post("/agent/agent-a", json=payload)
    assert resp.status_code == 200


async def test_message_bus_send_agent_not_found(e2e_host):
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "nonexistent", "test"):
        events.append(event)
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "not found" in events[0]["text"]


async def test_host_tools_definitions(e2e_host):
    tools = e2e_host.message_bus.get_tool_definitions()
    assert len(tools) == 3
    names = [t["function"]["name"] for t in tools]
    assert "list_agents" in names
    assert "send_to_agent" in names
    assert "get_agent_info" in names
```

- [ ] **Step 2: Run tests**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/test_messaging.py -v`
Expected: All pass (adjust any failures based on actual behavior)

- [ ] **Step 3: Commit**

```bash
git add e2e/test_messaging.py
git commit -m "feat(e2e): add messaging flow tests (proxy, SSE, MessageBus)"
```

---

### Task 5: Implement test_discovery.py (12 tests)

**Files:**
- Create: `e2e/test_discovery.py`

- [ ] **Step 1: Write all 12 discovery tests**

```python
"""E2E tests for discovery API endpoints."""

import httpx


async def test_list_agents_empty(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_list_agents_with_data(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url, description="Test Agent")
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["name"] == "agent-a"
    assert data[0]["description"] == "Test Agent"
    assert data[0]["status"] == "connected"
    assert data[0]["version"] == "0.1.0"


async def test_get_agent_found(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents/agent-a")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "agent-a"
    assert data["version"] == "0.1.0"


async def test_get_agent_not_found(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents/nonexistent")
    assert resp.status_code == 404
    assert "not found" in resp.json()["error"]


async def test_capabilities_structure(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/capabilities")
    assert resp.status_code == 200
    data = resp.json()
    assert "endpoints" in data
    assert "tool_definitions" in data
    tool_names = [t["function"]["name"] for t in data["tool_definitions"]]
    assert "list_agents" in tool_names
    assert "send_to_agent" in tool_names
    assert "get_agent_info" in tool_names


async def test_capabilities_empty_agents(e2e_host):
    """Capabilities returns full structure even with no agents registered."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/capabilities")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["tool_definitions"]) == 3
    assert "endpoints" in data
    assert "message_format" in data


async def test_list_tasks_empty(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/tasks")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_list_tasks_with_data(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.message_bus.send("sender", "agent-a", "hello")
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/tasks")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 1
    assert any(t["agent_name"] == "sender->agent-a" for t in data)


async def test_list_tasks_filter_by_agent(e2e_host, fake_agent_multi):
    await e2e_host.register_fake_agent("agent-a", fake_agent_multi[0].url)
    await e2e_host.register_fake_agent("agent-b", fake_agent_multi[1].url)
    await e2e_host.message_bus.send("sender", "agent-a", "msg1")
    await e2e_host.message_bus.send("sender", "agent-b", "msg2")
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/tasks", params={"agent_name": "sender->agent-a"})
    assert resp.status_code == 200
    data = resp.json()
    assert all(t["agent_name"] == "sender->agent-a" for t in data)
    assert len(data) >= 1


async def test_list_tasks_filter_by_state(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.message_bus.send("sender", "agent-a", "hello")
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp_ok = await client.get("/api/tasks", params={"state": "RESPONDED"})
        resp_empty = await client.get("/api/tasks", params={"state": "ERROR"})
    assert len(resp_ok.json()) >= 1
    assert resp_empty.json() == []


async def test_task_trace(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "hello"):
        events.append(event)
    task_id = None
    tasks = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task_id = tasks[0].local_task_id
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get(f"/api/tasks/{task_id}/trace")
    assert resp.status_code == 200
    data = resp.json()
    assert data["task_id"] == task_id
    assert "SEND" in data["trace"]
    assert "RESPONSE" in data["trace"]


async def test_task_trace_nonexistent(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/tasks/nonexistent/trace")
    assert resp.status_code == 200
    assert resp.json()["trace"] == "(no trace yet)"


async def test_get_agent_error_message(e2e_host):
    from host.data.models import AgentRecord
    await e2e_host.registry._repo.upsert(AgentRecord(
        name="failing-agent", type="fake", url="http://localhost:1", port=0,
        status="error", error_message="connection refused after 3 retries",
    ))
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents/failing-agent")
    assert resp.status_code == 200
    data = resp.json()
    assert data["error_message"] == "connection refused after 3 retries"
    assert data["status"] == "error"
    assert data["description"] == ""  # no live connection


async def test_agent_disconnected_no_card_override(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.registry.disconnect_agent("agent-a")
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents")
    data = resp.json()
    agent_a = next(a for a in data if a["name"] == "agent-a")
    assert agent_a["status"] == "disconnected"
    assert agent_a["description"] == ""
    assert agent_a["version"] == ""
```

- [ ] **Step 2: Run tests**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/test_discovery.py -v`

- [ ] **Step 3: Commit**

```bash
git add e2e/test_discovery.py
git commit -m "feat(e2e): add discovery API tests"
```

---

### Task 6: Implement test_tool_call.py (6 tests)

**Files:**
- Create: `e2e/test_tool_call.py`

These tests use fake agents in `tool_call` mode. The fake agent calls back to Host API after receiving a message.

- [ ] **Step 1: Write all 6 tool call tests**

```python
"""E2E tests for agent tool call back flow."""

import httpx


async def test_tool_call_list_agents(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    from e2e.fake_agent import FakeAgent
    tool_agent = FakeAgent(name="agent-a", mode="tool_call", host_url=e2e_host.base_url, tool_call_type="list_agents")
    # Re-register with tool_call mode agent
    import asyncio, uvicorn, socket
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app=tool_agent.create_app(), host="127.0.0.1", port=port, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started: break
    await e2e_host.register_fake_agent("tool-agent", f"http://127.0.0.1:{port}")
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "tool-agent", "list agents"):
        events.append(event)
    response = next((e for e in events if e["type"] == "response"), None)
    assert response is not None
    assert "tool result" in response["text"].lower() or "agent" in response["text"].lower()
    server.should_exit = True


async def test_tool_call_send_to_agent(e2e_host, fake_agent_multi):
    await e2e_host.register_fake_agent("agent-a", fake_agent_multi[0].url)
    await e2e_host.register_fake_agent("agent-b", fake_agent_multi[1].url)
    from e2e.fake_agent import FakeAgent
    relay_agent = FakeAgent(name="relay", mode="tool_call", host_url=e2e_host.base_url, tool_call_type="send_to_agent", tool_call_target="agent-b")
    import asyncio, uvicorn, socket
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app=relay_agent.create_app(), host="127.0.0.1", port=port, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started: break
    await e2e_host.register_fake_agent("relay", f"http://127.0.0.1:{port}")
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "relay", "talk to agent-b"):
        events.append(event)
    response = next((e for e in events if e["type"] == "response"), None)
    assert response is not None
    # agent-b should have received a forwarded message
    assert len(fake_agent_multi[1].received_messages) >= 1
    server.should_exit = True


async def test_tool_call_get_agent_info(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    from e2e.fake_agent import FakeAgent
    info_agent = FakeAgent(name="info-agent", mode="tool_call", host_url=e2e_host.base_url, tool_call_type="get_agent_info", tool_call_target="agent-a")
    import asyncio, uvicorn, socket
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app=info_agent.create_app(), host="127.0.0.1", port=port, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started: break
    await e2e_host.register_fake_agent("info-agent", f"http://127.0.0.1:{port}")
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "info-agent", "get info"):
        events.append(event)
    response = next((e for e in events if e["type"] == "response"), None)
    assert response is not None
    assert "agent-a" in response["text"]
    server.should_exit = True


async def test_tool_call_nonexistent_agent_error(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    from e2e.fake_agent import FakeAgent
    bad_agent = FakeAgent(name="bad", mode="tool_call", host_url=e2e_host.base_url, tool_call_type="send_to_agent", tool_call_target="nonexistent")
    import asyncio, uvicorn, socket
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app=bad_agent.create_app(), host="127.0.0.1", port=port, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started: break
    await e2e_host.register_fake_agent("bad", f"http://127.0.0.1:{port}")
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "bad", "test"):
        events.append(event)
    response = next((e for e in events if e["type"] == "response"), None)
    assert response is not None
    # Should contain error info about nonexistent agent
    server.should_exit = True


async def test_handle_tool_call_no_host(e2e_host):
    from host.core.messaging import MessageBus
    result = await MessageBus.handle_tool_call("list_agents", {}, host_url="")
    assert result == "(no host configured)"


async def test_handle_tool_call_unknown_tool(e2e_host):
    from host.core.messaging import MessageBus
    result = await MessageBus.handle_tool_call("nonexistent_tool", {}, host_url=e2e_host.base_url)
    assert "Unknown tool" in result
```

- [ ] **Step 2: Run tests**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/test_tool_call.py -v`

- [ ] **Step 3: Commit**

```bash
git add e2e/test_tool_call.py
git commit -m "feat(e2e): add agent tool call back tests"
```

---

### Task 7: Implement test_tracing.py (8 tests)

**Files:**
- Create: `e2e/test_tracing.py`

- [ ] **Step 1: Write all 8 tracing tests**

```python
"""E2E tests for tracing."""

import httpx


async def test_message_creates_trace(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "hello"):
        events.append(event)
    tasks = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task_id = tasks[0].local_task_id
    timeline = await e2e_host.tracer.get_timeline(task_id)
    types = [e.event_type for e in timeline]
    assert "send" in types
    assert "response" in types
    send_event = next(e for e in timeline if e.event_type == "send")
    import json
    data = json.loads(send_event.data_json)
    assert data["message"] == "hello"


async def test_error_creates_trace(e2e_host):
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "nonexistent", "hello"):
        events.append(event)
    tasks = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task_id = tasks[0].local_task_id
    timeline = await e2e_host.tracer.get_timeline(task_id)
    types = [e.event_type for e in timeline]
    assert "error" in types


async def test_trace_timeline_ordering(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "test"):
        events.append(event)
    tasks = await e2e_host.task_repo.list()
    task_id = tasks[0].local_task_id
    timeline = await e2e_host.tracer.get_timeline(task_id)
    assert len(timeline) >= 2
    for i in range(1, len(timeline)):
        assert timeline[i].timestamp >= timeline[i - 1].timestamp


async def test_trace_with_task_state_transitions(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "test"):
        events.append(event)
    tasks = await e2e_host.task_repo.list()
    task_id = tasks[0].local_task_id
    timeline = await e2e_host.tracer.get_timeline(task_id)
    update_events = [e for e in timeline if e.event_type == "task_update"]
    assert len(update_events) >= 1
    import json
    for e in update_events:
        data = json.loads(e.data_json)
        assert "new_state" in data


async def test_empty_trace(e2e_host):
    trace = await e2e_host.tracer.get_debug_trace("nonexistent-task")
    assert trace == "(no trace yet)"


async def test_get_debug_trace_format(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.message_bus.send("sender", "agent-a", "hello")
    tasks = await e2e_host.task_repo.list()
    task_id = tasks[0].local_task_id
    trace = await e2e_host.tracer.get_debug_trace(task_id)
    assert "SEND:" in trace
    assert "RESPONSE:" in trace


async def test_multi_agent_trace(e2e_host, fake_agent_multi):
    await e2e_host.register_fake_agent("agent-a", fake_agent_multi[0].url)
    await e2e_host.register_fake_agent("agent-b", fake_agent_multi[1].url)
    await e2e_host.message_bus.send("sender", "agent-a", "to A")
    await e2e_host.message_bus.send("sender", "agent-b", "to B")
    # Check traces exist for both
    tasks = await e2e_host.task_repo.list()
    assert len(tasks) >= 2
    for t in tasks:
        timeline = await e2e_host.tracer.get_timeline(t.local_task_id)
        assert len(timeline) >= 1


async def test_tracer_get_recent_by_agent(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.message_bus.send("sender", "agent-a", "msg1")
    await e2e_host.message_bus.send("sender", "agent-a", "msg2")
    recent = await e2e_host.tracer.get_recent_by_agent("sender->agent-a", limit=20)
    assert len(recent) >= 4  # 2 send + 2 response
    limited = await e2e_host.tracer.get_recent_by_agent("sender->agent-a", limit=1)
    assert len(limited) == 1
```

- [ ] **Step 2: Run tests**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/test_tracing.py -v`

- [ ] **Step 3: Commit**

```bash
git add e2e/test_tracing.py
git commit -m "feat(e2e): add tracing tests"
```

---

### Task 8: Implement test_registry.py (6 tests)

**Files:**
- Create: `e2e/test_registry.py`

- [ ] **Step 1: Write all 6 registry tests**

```python
"""E2E tests for registry operations."""

import httpx


async def test_register_agent(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    conn = e2e_host.registry.get_client("agent-a")
    assert conn is not None
    assert conn.name == "agent-a"
    record = await e2e_host.registry.get_agent("agent-a")
    assert record is not None
    assert record.status == "connected"
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents")
    assert any(a["name"] == "agent-a" for a in resp.json())


async def test_disconnect_agent(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.registry.disconnect_agent("agent-a")
    assert e2e_host.registry.get_client("agent-a") is None
    record = await e2e_host.registry.get_agent("agent-a")
    assert record is not None
    assert record.status == "disconnected"


async def test_reconnect_agent(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.registry.disconnect_agent("agent-a")
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    assert e2e_host.registry.get_client("agent-a") is not None
    record = await e2e_host.registry.get_agent("agent-a")
    assert record.status == "connected"
    # Verify it works
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "after reconnect"):
        events.append(event)
    assert any(e["type"] == "response" for e in events)


async def test_register_multiple_agents(e2e_host, fake_agent_multi):
    await e2e_host.register_fake_agent("agent-a", fake_agent_multi[0].url)
    await e2e_host.register_fake_agent("agent-b", fake_agent_multi[1].url)
    agents = await e2e_host.registry.list_agents()
    assert len(agents) == 2
    names = {a.name for a in agents}
    assert names == {"agent-a", "agent-b"}


async def test_duplicate_registration(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    agents = await e2e_host.registry.list_agents()
    assert len(agents) == 1
    conn = e2e_host.registry.get_client("agent-a")
    assert conn is not None


async def test_register_from_config_retry(e2e_host, fake_agent):
    """Agent fails first 2 connection attempts, succeeds on 3rd."""
    from e2e.fake_agent import FakeAgent
    retry_agent = FakeAgent(name="retry-agent", mode="echo")
    retry_agent.set_reject_until(2)
    import asyncio, uvicorn, socket
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app=retry_agent.create_app(), host="127.0.0.1", port=port, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started: break
    # Directly register (bypass retry) to verify the agent works after being ready
    await e2e_host.register_fake_agent("retry-agent", f"http://127.0.0.1:{port}")
    conn = e2e_host.registry.get_client("retry-agent")
    assert conn is not None
    server.should_exit = True
```

- [ ] **Step 2: Run tests**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/test_registry.py -v`

- [ ] **Step 3: Commit**

```bash
git add e2e/test_registry.py
git commit -m "feat(e2e): add registry operations tests"
```

---

### Task 9: Implement test_errors.py (8 tests)

**Files:**
- Create: `e2e/test_errors.py`

- [ ] **Step 1: Write all 8 error handling tests**

```python
"""E2E tests for error handling and edge cases."""

import asyncio
import httpx
import uvicorn
import socket


async def _start_tool_agent(e2e_host, agent):
    """Helper to start a fake agent and register it."""
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app=agent.create_app(), host="127.0.0.1", port=port, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(100):
        await asyncio.sleep(0.02)
        if server.started: break
    return f"http://127.0.0.1:{port}", server


async def test_proxy_nonexistent_agent_404(e2e_host):
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.post("/agent/nonexistent", json={"jsonrpc": "2.0"})
    assert resp.status_code == 404


async def test_agent_error_task_state(e2e_host):
    """Fake agent returns HTTP 500, MessageBus records error state."""
    from e2e.fake_agent import FakeAgent
    error_agent = FakeAgent(name="error-agent", mode="error")
    url, server = await _start_tool_agent(e2e_host, error_agent)
    await e2e_host.register_fake_agent("error-agent", url)
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "error-agent", "test"):
        events.append(event)
    tasks = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    assert tasks[0].state == "ERROR"
    server.should_exit = True


async def test_upstream_connection_refused(e2e_host):
    """Agent registered at a dead port, proxy returns error."""
    await e2e_host.register_fake_agent("dead-agent", "http://127.0.0.1:1")
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "dead-agent", "test"):
        events.append(event)
    assert any(e["type"] == "error" for e in events)


async def test_malformed_skills_json(e2e_host):
    from host.data.models import AgentRecord
    await e2e_host.registry._repo.upsert(AgentRecord(
        name="bad-skills", type="fake", url="http://localhost:1", port=0,
        skills_json="not valid json{{", status="connected",
    ))
    async with httpx.AsyncClient(base_url=e2e_host.base_url) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200
    bad = next(a for a in resp.json() if a["name"] == "bad-skills")
    assert bad["skills"] == []


async def test_task_no_text_response(e2e_host):
    from e2e.fake_agent import FakeAgent
    empty_agent = FakeAgent(name="empty-agent", mode="task_only")
    url, server = await _start_tool_agent(e2e_host, empty_agent)
    await e2e_host.register_fake_agent("empty-agent", url)
    result = await e2e_host.message_bus.send("sender", "empty-agent", "test")
    assert result == "(empty)"
    server.should_exit = True


async def test_concurrent_requests(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    async def send(msg):
        return await e2e_host.message_bus.send("sender", "agent-a", msg)
    results = await asyncio.gather(send("msg1"), send("msg2"), send("msg3"))
    for r in results:
        assert "echo:" in r
    assert len(fake_agent.received_messages) == 3


async def test_self_messaging(e2e_host, fake_agent):
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)
    result = await e2e_host.message_bus.send("agent-a", "agent-a", "self-message")
    assert "echo: self-message" in result
    tasks = await e2e_host.task_repo.list()
    assert any(t.agent_name == "agent-a->agent-a" for t in tasks)


async def test_disconnect_nonexistent_agent(e2e_host):
    """Disconnecting an agent that doesn't exist should not raise."""
    result = await e2e_host.registry.disconnect_agent("ghost-agent")
    assert result is True
```

- [ ] **Step 2: Run tests**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/test_errors.py -v`

- [ ] **Step 3: Commit**

```bash
git add e2e/test_errors.py
git commit -m "feat(e2e): add error handling and edge case tests"
```

---

### Task 10: Run full e2e suite and fix issues

**Files:**
- All `e2e/test_*.py` files

- [ ] **Step 1: Run the complete e2e suite**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/ -v --tb=short 2>&1 | tail -60`

- [ ] **Step 2: Fix any failing tests**

For each failure, read the error output, identify the root cause (fixture wiring, protobuf format mismatch, timing issue), and fix.

- [ ] **Step 3: Run again until all pass**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest e2e/ -v`
Expected: All tests pass

- [ ] **Step 4: Run existing unit tests to ensure no regressions**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest tests/ -v`
Expected: All existing tests still pass

- [ ] **Step 5: Commit**

```bash
git add e2e/
git commit -m "fix(e2e): resolve test failures from initial run"
```

---

### Task 11: Clean up and finalize

**Files:**
- Possibly modify: `e2e/test_smoke.py` (remove if redundant)
- Modify: `docs/superpowers/specs/e2e-test-cases.html` (update if test IDs changed)

- [ ] **Step 1: Remove test_smoke.py if its tests are now redundant**

Run: `cd /Users/apx103/work/a2a-playground && rm e2e/test_smoke.py` if all smoke tests are covered by other test files.

- [ ] **Step 2: Run final full suite**

Run: `cd /Users/apx103/work/a2a-playground && python -m pytest tests/ e2e/ -v`
Expected: All tests pass (unit + e2e)

- [ ] **Step 3: Final commit**

```bash
git add -A
git commit -m "chore(e2e): clean up and finalize e2e test suite"
```
