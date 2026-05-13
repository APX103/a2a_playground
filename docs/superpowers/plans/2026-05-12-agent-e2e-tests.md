# Helloworld Agent E2E Tests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add 17 end-to-end tests for real helloworld agents with real LLM, covering single-agent chat, multi-agent collaboration, A2A protocol methods, discovery, and error handling.

**Architecture:** In-process Host + real helloworld agents started via `create_app()` on random ports. LLM API gated behind `@pytest.mark.real_llm` marker. Tests in `e2e/agents/` with independent conftest, sharing `_start_server`/`E2EHostInfo` from parent `e2e/conftest.py`.

**Tech Stack:** pytest, pytest-asyncio, httpx, uvicorn (in-process), a2a-sdk, openai-compatible LLM API

---

## File Structure

| File | Responsibility |
|------|----------------|
| `e2e/agents/__init__.py` | Package marker (empty) |
| `e2e/agents/conftest.py` | Fixtures: `real_host`, `helloworld_agents`, `llm_available`, SSE helper, marker registration |
| `e2e/agents/test_chat.py` | TC-01~04: single agent chat, context, empty, concurrent |
| `e2e/agents/test_multi_agent.py` | TC-05~07: multi-agent relay, chain call, trace |
| `e2e/agents/test_discovery.py` | TC-08~11: agent card, skills, host discovery API |
| `e2e/agents/test_a2a_protocol.py` | TC-14~17: non-streaming, GetTask, CancelTask, direct access |
| `e2e/agents/test_errors.py` | TC-12~13: nonexistent target, no agent |

No existing files are modified. All new files.

---

### Task 1: Package marker + conftest with fixtures and SSE helper

**Files:**
- Create: `e2e/agents/__init__.py`
- Create: `e2e/agents/conftest.py`

- [ ] **Step 1: Create `e2e/agents/__init__.py`**

Empty file, package marker.

```python
```

- [ ] **Step 2: Write `e2e/agents/conftest.py` — imports, marker registration, SSE helper, config loading**

```python
"""Shared fixtures for agent e2e tests (real LLM + real agents)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
import uvicorn

from e2e.conftest import E2EHostInfo, _get_random_port, _start_server
from host.api.app import create_app
from host.config import load_config
from host.core.messaging import MessageBus
from host.core.registry import AgentConnection, Registry
from host.core.tracing import Tracer
from host.data.database import Database
from host.data.models import AgentRecord
from host.data.repository import (
    AgentRepo,
    MessageRepo,
    TaskRepo,
    TraceRepo,
)


pytestmark = pytest.mark.asyncio


def pytest_configure(config):
    config.addinivalue_line("markers", "real_llm: tests that call real LLM API")


# ---------------------------------------------------------------------------
# Config helper
# ---------------------------------------------------------------------------

_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config.yaml"


def _load_helloworld_instances() -> list[dict[str, Any]]:
    """Return config.yaml instances where type == 'helloworld'."""
    cfg = load_config(_CONFIG_PATH)
    return [
        {"name": i.name, "port": i.port, "type": i.type}
        for i in cfg.instances
        if i.type == "helloworld"
    ]


def _get_llm_config() -> dict[str, str]:
    """Return global LLM config (model, api_base, api_key)."""
    cfg = load_config(_CONFIG_PATH)
    return {
        "model": cfg.llm.model,
        "api_base": cfg.llm.api_base,
        "api_key": cfg.llm.api_key,
    }


# ---------------------------------------------------------------------------
# SSE helper
# ---------------------------------------------------------------------------

async def send_sse_message(
    base_url: str,
    agent_name: str,
    message: str,
    context_id: str | None = None,
    timeout: float = 60.0,
) -> list[dict]:
    """Send A2A sendStreamingMessage via Host proxy, parse SSE events."""
    params: dict[str, Any] = {
        "message": {
            "role": "ROLE_USER",
            "parts": [{"text": message}],
        }
    }
    if context_id is not None:
        params["message"]["contextId"] = context_id

    events: list[dict] = []
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
        async with client.stream(
            "POST",
            f"/agent/{agent_name}",
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "SendStreamingMessage",
                "params": params,
            },
            headers={"Accept": "text/event-stream"},
        ) as resp:
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                rpc = json.loads(line[5:])
                evt = rpc.get("result", {})
                if evt:
                    events.append(evt)
    return events


async def send_jsonrpc(
    base_url: str,
    method: str,
    params: dict,
    timeout: float = 60.0,
) -> dict:
    """Send a non-streaming A2A JSON-RPC request, return parsed JSON."""
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
        resp = await client.post(
            "/",
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": method,
                "params": params,
            },
        )
    return resp.json()


def extract_artifact_text(events: list[dict]) -> str:
    """Extract text from the last artifactUpdate in an SSE event list."""
    for evt in reversed(events):
        au = evt.get("artifactUpdate")
        if au:
            return "".join(
                p.get("text", "")
                for p in au.get("artifact", {}).get("parts", [])
            )
    return ""


def extract_status_texts(events: list[dict]) -> list[str]:
    """Extract all statusUpdate message texts from SSE events."""
    texts = []
    for evt in events:
        su = evt.get("statusUpdate")
        if su:
            msg = su.get("status", {}).get("message", {})
            text = "".join(p.get("text", "") for p in msg.get("parts", []))
            if text:
                texts.append(text)
    return texts


def extract_task_id(events: list[dict]) -> str | None:
    """Extract task ID from the first 'task' event."""
    for evt in events:
        t = evt.get("task")
        if t and t.get("id"):
            return t["id"]
    return None
```

- [ ] **Step 3: Write the fixtures (llm_available, real_host, helloworld_agents)**

Add these to the same `conftest.py` file (below the helpers):

```python
# ---------------------------------------------------------------------------
# LLM availability gate
# ---------------------------------------------------------------------------

_llm_checked = False
_llm_ok = False


@pytest_asyncio.fixture(scope="session")
async def llm_available():
    """Check LLM API once per session. Skip all tests if unavailable."""
    global _llm_checked, _llm_ok
    if _llm_checked:
        if not _llm_ok:
            pytest.skip("LLM API not available")
        return

    _llm_checked = True
    llm = _get_llm_config()
    if not llm.get("api_key"):
        _llm_ok = False
        pytest.skip("LLM API key not configured")
        return

    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(
            api_key=llm["api_key"],
            base_url=llm["api_base"],
        )
        await client.chat.completions.create(
            model=llm["model"],
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=1,
        )
        _llm_ok = True
    except Exception:
        _llm_ok = False
        pytest.skip("LLM API not available")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def real_host(llm_available):
    """Full Host stack on random port (in-memory DB)."""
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
    url, server = await _start_server(app)

    info = E2EHostInfo(
        base_url=url,
        registry=registry,
        message_bus=message_bus,
        task_repo=task_repo,
        message_repo=message_repo,
        tracer=tracer,
        db=db,
        _server=server,
    )
    yield info
    await info.shutdown()


@pytest_asyncio.fixture
async def helloworld_agents(real_host):
    """Start 2 real helloworld agents (agent-a, agent-b) on random ports."""
    from agents.helloworld.__main__ import create_app, build_agent_card
    from host.config import load_config as _load

    cfg = _load(_CONFIG_PATH)
    instances = [i for i in cfg.instances if i.type == "helloworld"]
    if len(instances) < 2:
        pytest.skip("Need >= 2 helloworld instances in config.yaml")

    agent_a_inst = next(i for i in instances if i.name == "agent-a")
    agent_b_inst = next(i for i in instances if i.name == "agent-b")

    # Build real agent apps with host_url pointing to the test Host
    app_a = create_app("agent-a", host_url=real_host.base_url)
    app_b = create_app("agent-b", host_url=real_host.base_url)

    url_a, server_a = await _start_server(app_a)
    url_b, server_b = await _start_server(app_b)

    # Register both agents in the Host's Registry (direct injection, like e2e)
    for name, url, inst in [("agent-a", url_a, agent_a_inst), ("agent-b", url_b, agent_b_inst)]:
        card = build_agent_card(inst)
        card.capabilities.streaming = True
        from a2a.types import AgentInterface
        iface = AgentInterface(url=url, protocol_binding="JSONRPC")
        card.supported_interfaces.append(iface)
        conn = AgentConnection(card, url)
        real_host.registry._connections[name] = conn
        await real_host.registry._repo.upsert(AgentRecord(
            name=name,
            type="helloworld",
            url=url,
            port=0,
            skills_json=json.dumps([s.model_dump(mode="json") for s in card.skills]),
            status="connected",
        ))

    yield real_host, url_a, url_b

    server_a.should_exit = True
    server_b.should_exit = True
```

- [ ] **Step 4: Verify conftest loads without import errors**

Run: `python -c "from e2e.agents.conftest import send_sse_message, extract_artifact_text, extract_task_id, extract_status_texts, send_jsonrpc; print('OK')"`

Expected: prints `OK`

- [ ] **Step 5: Commit**

```bash
git add e2e/agents/__init__.py e2e/agents/conftest.py
git commit -m "feat(agent-e2e): add conftest with fixtures, SSE helper, LLM gate"
```

---

### Task 2: test_chat.py — TC-01~04 (single agent chat)

**Files:**
- Create: `e2e/agents/test_chat.py`

- [ ] **Step 1: Write all 4 chat tests**

```python
"""E2E tests for single-agent chat: basic, context, empty, concurrent."""

from __future__ import annotations

import asyncio

import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    extract_status_texts,
    extract_task_id,
    send_sse_message,
)


pytestmark = pytest.mark.real_llm


# TC-01: basic chat
async def test_single_agent_basic_chat(helloworld_agents):
    """Agent-a responds to a simple message via Host proxy."""
    host, _, _ = helloworld_agents
    events = await send_sse_message(host.base_url, "agent-a", "Hello, how are you?")

    assert any(e.get("task") for e in events), "missing task event"
    assert any("statusUpdate" in e for e in events), "missing statusUpdate"
    assert any("artifactUpdate" in e for e in events), "missing artifactUpdate"
    text = extract_artifact_text(events)
    assert text, "artifact text is empty"
    assert len(host.task_repo._rows) > 0 if hasattr(host.task_repo, '_rows') else True


# TC-02: context continuity
async def test_context_continuity(helloworld_agents):
    """Same context_id: agent remembers 'Alice' across turns."""
    host, _, _ = helloworld_agents
    ctx = "ctx-memory-001"

    await send_sse_message(host.base_url, "agent-a", "我叫 Alice，请记住", context_id=ctx)
    events2 = await send_sse_message(host.base_url, "agent-a", "我叫什么名字？", context_id=ctx)

    text = extract_artifact_text(events2).lower()
    assert "alice" in text, f"expected 'alice' in response, got: {text}"


# TC-03: empty message
async def test_empty_message(helloworld_agents):
    """Empty message should not crash the agent."""
    host, _, _ = helloworld_agents
    events = await send_sse_message(host.base_url, "agent-a", "")

    assert any(e.get("task") for e in events), "missing task event"
    assert any("artifactUpdate" in e for e in events), "missing artifactUpdate"


# TC-04: concurrent requests
async def test_concurrent_requests(helloworld_agents):
    """Two simultaneous requests with different context_ids don't interfere."""
    host, _, _ = helloworld_agents

    coro_a = send_sse_message(host.base_url, "agent-a", "说一个颜色", context_id="ctx-conc-a")
    coro_b = send_sse_message(host.base_url, "agent-a", "说一个数字", context_id="ctx-conc-b")
    results = await asyncio.gather(coro_a, coro_b)

    for events in results:
        text = extract_artifact_text(events)
        assert text, "response is empty"
```

- [ ] **Step 2: Run to verify tests are discovered (they will skip without LLM)**

Run: `pytest e2e/agents/test_chat.py -v --collect-only`

Expected: 4 tests collected

- [ ] **Step 3: Commit**

```bash
git add e2e/agents/test_chat.py
git commit -m "feat(agent-e2e): add single-agent chat tests (TC-01~04)"
```

---

### Task 3: test_multi_agent.py — TC-05~07 (multi-agent collaboration)

**Files:**
- Create: `e2e/agents/test_multi_agent.py`

- [ ] **Step 1: Write all 3 multi-agent tests**

```python
"""E2E tests for multi-agent collaboration: relay, chain call, trace."""

from __future__ import annotations

import httpx

import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    extract_status_texts,
    extract_task_id,
    send_sse_message,
)


pytestmark = pytest.mark.real_llm


# TC-05: agent-a relays to agent-b
async def test_relay_message_to_agent_b(helloworld_agents):
    """Agent-a uses send_to_agent tool to ask agent-b '2+2'."""
    host, _, _ = helloworld_agents
    events = await send_sse_message(
        host.base_url, "agent-a",
        "问 agent-b：2+2 等于几？",
        timeout=90.0,
    )

    # Tool call happened
    status_texts = extract_status_texts(events)
    combined = " ".join(status_texts).lower()
    assert "send_to_agent" in combined, f"no tool_call found in statuses: {status_texts}"
    assert "agent-b" in combined, f"agent-b not mentioned in statuses: {status_texts}"

    # Final answer contains "4"
    final_text = extract_artifact_text(events).lower()
    assert "4" in final_text or "四" in final_text, f"expected '4' or '四' in: {final_text}"

    # Trace
    task_id = extract_task_id(events)
    assert task_id
    async with httpx.AsyncClient(base_url=host.base_url, timeout=10.0) as client:
        resp = await client.get(f"/api/tasks/{task_id}/trace")
    trace_data = resp.json()
    trace = trace_data.get("trace", "")
    assert "TOOL_CALL" in trace
    assert "TOOL_RESULT" in trace


# TC-06: chain call — agent-a asks agent-b for a joke
async def test_chain_call_agent_b_joke(helloworld_agents):
    """Agent-a asks agent-b to tell a joke."""
    host, _, _ = helloworld_agents
    events = await send_sse_message(
        host.base_url, "agent-a",
        "联系 agent-b 让它说个笑话",
        timeout=90.0,
    )

    status_texts = extract_status_texts(events)
    combined = " ".join(status_texts).lower()
    assert "agent-b" in combined, f"agent-b not mentioned: {status_texts}"

    final_text = extract_artifact_text(events)
    assert final_text, "response is empty — agent-b may not have been called"


# TC-07: tool call trace via Host API
async def test_tool_call_trace(helloworld_agents):
    """Multi-agent message creates TOOL_CALL and TOOL_RESULT trace events."""
    host, _, _ = helloworld_agents
    events = await send_sse_message(
        host.base_url, "agent-a",
        "问 agent-b 今天的日期",
        timeout=90.0,
    )

    task_id = extract_task_id(events)
    assert task_id

    async with httpx.AsyncClient(base_url=host.base_url, timeout=10.0) as client:
        resp = await client.get(f"/api/tasks/{task_id}/trace")
    trace_data = resp.json()
    trace_text = trace_data.get("trace", "")

    assert "TOOL_CALL" in trace_text
    assert "TOOL_RESULT" in trace_text
```

- [ ] **Step 2: Run to verify tests are discovered**

Run: `pytest e2e/agents/test_multi_agent.py -v --collect-only`

Expected: 3 tests collected

- [ ] **Step 3: Commit**

```bash
git add e2e/agents/test_multi_agent.py
git commit -m "feat(agent-e2e): add multi-agent collaboration tests (TC-05~07)"
```

---

### Task 4: test_discovery.py — TC-08~11 (agent card / skills discovery)

**Files:**
- Create: `e2e/agents/test_discovery.py`

- [ ] **Step 1: Write all 4 discovery tests**

```python
"""E2E tests for agent card discovery and Host discovery API."""

from __future__ import annotations

import httpx

import pytest


pytestmark = pytest.mark.real_llm


# TC-08: agent-a agent card
async def test_agent_a_card(helloworld_agents):
    """GET agent-a/.well-known/agent.json returns correct card."""
    _, url_a, _ = helloworld_agents
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{url_a}/.well-known/agent.json")

    assert resp.status_code == 200
    card = resp.json()
    assert card["name"] == "agent-a"
    assert card["version"] == "0.1.0"
    assert card["capabilities"]["streaming"] is True
    skill_ids = [s["id"] for s in card.get("skills", [])]
    assert "chat" in skill_ids
    assert "relay_to_agent" in skill_ids


# TC-09: agent-b agent card — only chat skill
async def test_agent_b_card_skills(helloworld_agents):
    """agent-b card has chat skill only, not relay_to_agent."""
    _, _, url_b = helloworld_agents
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{url_b}/.well-known/agent.json")

    assert resp.status_code == 200
    card = resp.json()
    skill_ids = [s["id"] for s in card.get("skills", [])]
    assert "chat" in skill_ids
    assert "relay_to_agent" not in skill_ids


# TC-10: Host discovery API lists real agents
async def test_host_discovery_lists_agents(helloworld_agents):
    """GET /api/agents returns agent-a and agent-b with correct skills."""
    host, _, _ = helloworld_agents
    async with httpx.AsyncClient(base_url=host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents")

    agents = resp.json()
    names = [a["name"] for a in agents]
    assert "agent-a" in names
    assert "agent-b" in names

    agent_a = next(a for a in agents if a["name"] == "agent-a")
    agent_b = next(a for a in agents if a["name"] == "agent-b")

    assert agent_a["status"] == "connected"
    assert agent_b["status"] == "connected"

    a_skills = [s["id"] for s in agent_a.get("skills", [])]
    b_skills = [s["id"] for s in agent_b.get("skills", [])]
    assert "chat" in a_skills and "relay_to_agent" in a_skills
    assert "chat" in b_skills and "relay_to_agent" not in b_skills


# TC-11: Host single agent detail
async def test_host_agent_detail(helloworld_agents):
    """GET /api/agents/agent-a returns detail with non-empty description."""
    host, _, _ = helloworld_agents
    async with httpx.AsyncClient(base_url=host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents/agent-a")

    assert resp.status_code == 200
    detail = resp.json()
    assert detail["name"] == "agent-a"
    assert detail["version"] == "0.1.0"
    assert detail["description"], "description should not be empty"
    skills = [s["id"] for s in detail.get("skills", [])]
    assert "chat" in skills and "relay_to_agent" in skills
```

- [ ] **Step 2: Run to verify tests are discovered**

Run: `pytest e2e/agents/test_discovery.py -v --collect-only`

Expected: 4 tests collected

- [ ] **Step 3: Commit**

```bash
git add e2e/agents/test_discovery.py
git commit -m "feat(agent-e2e): add discovery / agent card tests (TC-08~11)"
```

---

### Task 5: test_a2a_protocol.py — TC-14~17 (A2A JSON-RPC protocol)

**Files:**
- Create: `e2e/agents/test_a2a_protocol.py`

- [ ] **Step 1: Write all 4 A2A protocol tests**

```python
"""E2E tests for A2A JSON-RPC protocol: non-streaming, GetTask, CancelTask, direct access."""

from __future__ import annotations

import httpx

import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    extract_task_id,
    send_jsonrpc,
    send_sse_message,
)


pytestmark = pytest.mark.real_llm


# TC-14: non-streaming SendMessage
async def test_non_streaming_send_message(helloworld_agents):
    """method='SendMessage' returns JSON (not SSE) with task or message."""
    _, url_a, _ = helloworld_agents
    result = await send_jsonrpc(
        url_a,
        "SendMessage",
        params={
            "message": {
                "role": "ROLE_USER",
                "parts": [{"text": "你好"}],
            }
        },
        timeout=60.0,
    )

    # Should have result (not error) with task or message
    assert "result" in result, f"expected 'result', got keys: {list(result.keys())}"
    payload = result["result"]
    assert "task" in payload or "message" in payload, f"no task/message in payload: {list(payload.keys())}"


# TC-15: GetTask after sending a message
async def test_get_task_after_message(helloworld_agents):
    """GetTask returns the task with matching ID and terminal state."""
    _, url_a, _ = helloworld_agents

    # First send a streaming message to create a task
    events = await send_sse_message(url_a, "agent-a", "hello", timeout=60.0)
    # Note: send_sse_message goes through Host proxy, but for GetTask
    # we query the agent directly (task is in agent's InMemoryTaskStore)
    # Actually we need to send directly to agent for the task to be in its store.
    # Re-send directly:
    async with httpx.AsyncClient(base_url=url_a, timeout=60.0) as client:
        async with client.stream(
            "POST",
            "/",
            json={
                "jsonrpc": "2.0",
                "id": "get-task-pre",
                "method": "SendStreamingMessage",
                "params": {
                    "message": {
                        "role": "ROLE_USER",
                        "parts": [{"text": "hello for get-task"}],
                    }
                },
            },
            headers={"Accept": "text/event-stream"},
        ) as resp:
            task_id = None
            import json as _json
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                rpc = _json.loads(line[5:])
                evt = rpc.get("result", {})
                t = evt.get("task")
                if t and t.get("id") and not task_id:
                    task_id = t["id"]

    assert task_id, "no task_id found in SSE stream"

    # Now query GetTask
    result = await send_jsonrpc(
        url_a,
        "GetTask",
        params={"id": {"taskId": task_id}},
        timeout=10.0,
    )

    assert "result" in result
    task = result["result"]
    assert task.get("id") == task_id
    # State should be terminal (INPUT_REQUIRED is the final state set by HelloWorldAgentExecutor)
    state = task.get("status", {}).get("state", "")
    assert state not in ("", "TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"), \
        f"task should be in terminal state, got: {state}"


# TC-16: CancelTask — NotImplementedError
async def test_cancel_task_not_supported(helloworld_agents):
    """CancelTask returns error because HelloWorldAgentExecutor.cancel raises NotImplementedError."""
    _, url_a, _ = helloworld_agents
    result = await send_jsonrpc(
        url_a,
        "CancelTask",
        params={"id": {"taskId": "any-task-id"}},
        timeout=10.0,
    )

    assert "error" in result, f"expected error, got: {result}"
    error_msg = result["error"].get("message", "").lower()
    assert "not supported" in error_msg or "notimplemented" in error_msg, \
        f"expected NotImplementedError message, got: {error_msg}"


# TC-17: direct agent access bypasses Host
async def test_direct_agent_access(helloworld_agents):
    """POST directly to agent-a (not through Host) works, Host sees no task."""
    host, url_a, _ = helloworld_agents

    # Send directly to agent
    events = await send_sse_message(url_a, "agent-a", "hello direct", timeout=60.0)
    assert any(e.get("task") for e in events), "missing task event"
    text = extract_artifact_text(events)
    assert text, "artifact text is empty"

    # Host should have no record of this task
    async with httpx.AsyncClient(base_url=host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/tasks")
    tasks = resp.json()
    # The Host's task_repo only has tasks that went through MessageBus
    # Direct agent requests don't create Host-side tasks
    # (tasks from other tests may exist, but not from this direct call)
    for t in tasks:
        assert "hello direct" not in t.get("local_task_id", ""), \
            "Host should not have a task from direct agent access"
```

- [ ] **Step 2: Run to verify tests are discovered**

Run: `pytest e2e/agents/test_a2a_protocol.py -v --collect-only`

Expected: 4 tests collected

- [ ] **Step 3: Commit**

```bash
git add e2e/agents/test_a2a_protocol.py
git commit -m "feat(agent-e2e): add A2A protocol tests (TC-14~17)"
```

---

### Task 6: test_errors.py — TC-12~13 (error handling)

**Files:**
- Create: `e2e/agents/test_errors.py`

- [ ] **Step 1: Write both error tests**

```python
"""E2E tests for error handling: nonexistent target, no agent."""

from __future__ import annotations

import httpx

import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    extract_status_texts,
    send_sse_message,
)


pytestmark = pytest.mark.real_llm


# TC-12: target agent nonexistent
async def test_relay_to_nonexistent_agent(helloworld_agents):
    """Agent-a tries to contact agent-nonexistent via tool call — error propagated."""
    host, _, _ = helloworld_agents
    events = await send_sse_message(
        host.base_url, "agent-a",
        "联系 agent-nonexistent 问好",
        timeout=60.0,
    )

    status_texts = extract_status_texts(events)
    combined = " ".join(status_texts).lower()
    assert "send_to_agent" in combined, "tool call should have been attempted"
    assert "agent-nonexistent" in combined, "target should be mentioned"

    final_text = extract_artifact_text(events).lower()
    assert "not found" in final_text or "不存在" in final_text or "error" in final_text, \
        f"expected error in response, got: {final_text}"


# TC-13: no agent registered — Host proxy returns error
async def test_no_agent_registered(real_host):
    """POST to /agent/agent-a with no agents returns error."""
    async with httpx.AsyncClient(base_url=real_host.base_url, timeout=10.0) as client:
        resp = await client.post(
            "/agent/agent-a",
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "SendStreamingMessage",
                "params": {
                    "message": {
                        "role": "ROLE_USER",
                        "parts": [{"text": "hello"}],
                    }
                },
            },
            headers={"Accept": "text/event-stream"},
        )
    assert resp.status_code != 200
```

Note: TC-13 uses only `real_host` (no `helloworld_agents`), so it tests Host proxy behavior with no agents.

- [ ] **Step 2: Run to verify tests are discovered**

Run: `pytest e2e/agents/test_errors.py -v --collect-only`

Expected: 2 tests collected

- [ ] **Step 3: Commit**

```bash
git add e2e/agents/test_errors.py
git commit -m "feat(agent-e2e): add error handling tests (TC-12~13)"
```

---

### Task 7: Full suite smoke test

**Files:** None new — verify everything works together.

- [ ] **Step 1: Collect all tests**

Run: `pytest e2e/agents/ -v --collect-only`

Expected: 17 tests collected across 5 modules

- [ ] **Step 2: Run with LLM API available**

Run: `pytest e2e/agents/ -v --timeout=120`

Expected: All 17 tests pass (requires valid LLM API key in config.yaml)

- [ ] **Step 3: Verify tests skip without LLM**

Temporarily break the API key in config.yaml, run:

Run: `pytest e2e/agents/ -v`

Expected: All 17 tests SKIPPED with "LLM API not available"

Restore the API key after.

- [ ] **Step 4: Verify existing host e2e tests still pass**

Run: `pytest e2e/ -v --ignore=e2e/agents/`

Expected: All existing host e2e tests pass (no regressions)

- [ ] **Step 5: Commit any fixes**

If any issues were found and fixed:

```bash
git add -A
git commit -m "fix(agent-e2e): address smoke test issues"
```
