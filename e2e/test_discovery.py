"""E2E tests for discovery: agent listing, capabilities, tasks, traces."""

from __future__ import annotations

import httpx
import pytest

from e2e.conftest import start_custom_agent
from e2e.fake_agent import FakeAgent
from host.data.models import AgentRecord


pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Task 5.1 — List agents (empty)
# ---------------------------------------------------------------------------

async def test_list_agents_empty(e2e_host):
    """GET /api/agents with no agents should return []."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200
    assert resp.json() == []


# ---------------------------------------------------------------------------
# Task 5.2 — List agents (with data)
# ---------------------------------------------------------------------------

async def test_list_agents_with_data(e2e_host, fake_agent):
    """GET /api/agents should return agent with name, description, status, version."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200
    agents = resp.json()
    assert len(agents) == 1
    agent = agents[0]
    assert agent["name"] == "agent-a"
    assert agent["status"] == "connected"
    assert "version" in agent
    assert "description" in agent
    assert agent["url"] == "/agent/agent-a"


# ---------------------------------------------------------------------------
# Task 5.3 — Get single agent (found)
# ---------------------------------------------------------------------------

async def test_get_agent_found(e2e_host, fake_agent):
    """GET /api/agents/agent-a should return 200 with name and version."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents/agent-a")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "agent-a"
    assert "version" in data


# ---------------------------------------------------------------------------
# Task 5.4 — Get single agent (not found)
# ---------------------------------------------------------------------------

async def test_get_agent_not_found(e2e_host):
    """GET /api/agents/nonexistent should return 404."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents/nonexistent")
    assert resp.status_code == 404
    data = resp.json()
    assert "not found" in data.get("error", "").lower()


# ---------------------------------------------------------------------------
# Task 5.5 — Capabilities structure
# ---------------------------------------------------------------------------

async def test_capabilities_structure(e2e_host):
    """GET /api/capabilities should return endpoints + 3 tool definitions."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/capabilities")
    assert resp.status_code == 200
    data = resp.json()

    assert "endpoints" in data
    assert "tool_definitions" in data
    tool_names = {t["function"]["name"] for t in data["tool_definitions"]}
    assert tool_names == {"list_agents", "send_to_agent", "get_agent_info"}


# ---------------------------------------------------------------------------
# Task 5.6 — Capabilities returns full structure even with no agents
# ---------------------------------------------------------------------------

async def test_capabilities_empty_agents(e2e_host):
    """GET /api/capabilities should return full structure regardless of agents."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/capabilities")
    assert resp.status_code == 200
    data = resp.json()

    assert len(data["tool_definitions"]) == 3
    assert "endpoints" in data
    assert "message_format" in data


# ---------------------------------------------------------------------------
# Task 5.7 — List tasks (empty)
# ---------------------------------------------------------------------------

async def test_list_tasks_empty(e2e_host):
    """GET /api/tasks with no tasks should return empty page."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/tasks")
    assert resp.status_code == 200
    data = resp.json()
    assert data["items"] == []
    assert data["total"] == 0


# ---------------------------------------------------------------------------
# Task 5.8 — List tasks (with data)
# ---------------------------------------------------------------------------

async def test_list_tasks_with_data(e2e_host, fake_agent):
    """After sending a message, GET /api/tasks should include a task."""
    await e2e_host.message_bus.send("user", "agent-a", "hello")

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/tasks")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) >= 1
    # The task agent_name is "agent-a" (target agent only)
    agent_names = {t["agent_name"] for t in data["items"]}
    assert "agent-a" in agent_names


# ---------------------------------------------------------------------------
# Task 5.9 — List tasks filtered by agent_name
# ---------------------------------------------------------------------------

async def test_list_tasks_filter_by_agent(e2e_host):
    """Register 2 agents, send to each, filter by agent_name."""
    agent_a = FakeAgent(name="agent-a", mode="echo")
    agent_b = FakeAgent(name="agent-b", mode="echo")
    info_a, server_a = await start_custom_agent(e2e_host, agent_a)
    info_b, server_b = await start_custom_agent(e2e_host, agent_b)

    await e2e_host.message_bus.send("user", "agent-a", "hello a")
    await e2e_host.message_bus.send("user", "agent-b", "hello b")

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp_a = await client.get("/api/tasks", params={"agent_name": "agent-a"})
        resp_b = await client.get("/api/tasks", params={"agent_name": "agent-b"})

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200

    tasks_a = resp_a.json()["items"]
    tasks_b = resp_b.json()["items"]

    # All tasks in resp_a should have agent_name "agent-a"
    for t in tasks_a:
        assert t["agent_name"] == "agent-a"
    # All tasks in resp_b should have agent_name "agent-b"
    for t in tasks_b:
        assert t["agent_name"] == "agent-b"

    server_a.should_exit = True
    server_b.should_exit = True


# ---------------------------------------------------------------------------
# Task 5.10 — List tasks filtered by state
# ---------------------------------------------------------------------------

async def test_list_tasks_filter_by_state(e2e_host, fake_agent):
    """Send a message (state=RESPONDED), filter by RESPONDED and ERROR."""
    await e2e_host.message_bus.send("user", "agent-a", "filter test")

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp_responded = await client.get("/api/tasks", params={"state": "RESPONDED"})
        resp_error = await client.get("/api/tasks", params={"state": "ERROR"})

    assert resp_responded.status_code == 200
    assert resp_error.status_code == 200

    tasks_responded = resp_responded.json()["items"]
    tasks_error = resp_error.json()["items"]

    assert len(tasks_responded) >= 1
    assert len(tasks_error) == 0


# ---------------------------------------------------------------------------
# Task 5.11 — Task trace
# ---------------------------------------------------------------------------

async def test_task_trace(e2e_host, fake_agent):
    """GET /api/tasks/{id}/trace should contain SEND and RESPONSE."""
    result = await e2e_host.message_bus.send("user", "agent-a", "trace me")

    # Get the task from DB to find its ID.
    tasks, _ = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task = tasks[0]

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get(f"/api/tasks/{task.local_task_id}/trace")
    assert resp.status_code == 200
    data = resp.json()
    trace = data["trace"]
    assert "SEND" in trace
    assert "RESPONSE" in trace


# ---------------------------------------------------------------------------
# Task 5.12 — Task trace for nonexistent task
# ---------------------------------------------------------------------------

async def test_task_trace_nonexistent(e2e_host):
    """GET /api/tasks/nonexistent/trace should return '(no trace yet)'."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/tasks/nonexistent/trace")
    assert resp.status_code == 200
    data = resp.json()
    assert data["trace"] == "(no trace yet)"


# ---------------------------------------------------------------------------
# Task 5.13 — Agent with error status shows error_message
# ---------------------------------------------------------------------------

async def test_get_agent_error_message(e2e_host):
    """Upsert agent with status=error, verify error_message in response."""
    await e2e_host.registry._repo.upsert(AgentRecord(
        name="bad-agent",
        type="fake",
        url="http://127.0.0.1:9999",
        port=0,
        skills_json="[]",
        status="error",
        error_message="connection refused",
    ))

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents/bad-agent")
    assert resp.status_code == 200
    data = resp.json()
    assert data["error_message"] == "connection refused"
    assert data["description"] == ""
    assert data["status"] == "error"


# ---------------------------------------------------------------------------
# Task 5.14 — Disconnected agent has no live card data
# ---------------------------------------------------------------------------

async def test_agent_disconnected_no_card_override(e2e_host):
    """Register then disconnect agent; verify status=disconnected, desc='', version=''."""
    agent = FakeAgent(name="agent-a", mode="echo")
    info, server = await start_custom_agent(e2e_host, agent)

    # Verify connected state first
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents/agent-a")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "connected"

    # Disconnect
    await e2e_host.registry.disconnect_agent("agent-a")

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents/agent-a")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "disconnected"
    assert data["description"] == ""
    assert data["version"] == ""

    server.should_exit = True
