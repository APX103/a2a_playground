"""E2E tests for error handling: 404s, upstream failures, edge cases."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from e2e.conftest import start_custom_agent
from e2e.fake_agent import FakeAgent
from host.data.models import AgentRecord


pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Task 9.1 — Proxy returns 404 for nonexistent agent
# ---------------------------------------------------------------------------

async def test_proxy_nonexistent_agent_404(e2e_host):
    """POST /agent/nonexistent should return 404."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.post(
            "/agent/nonexistent",
            json={"jsonrpc": "2.0", "id": "1", "method": "sendStreamingMessage",
                  "params": {"message": {"role": "ROLE_USER", "parts": [{"text": "hi"}]}}},
        )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Task 9.2 — Agent error mode sets task state to ERROR
# ---------------------------------------------------------------------------

async def test_agent_error_task_state(e2e_host):
    """Agent returning HTTP 500 should result in task state ERROR."""
    agent = FakeAgent(name="error-agent", mode="error")
    info, server = await start_custom_agent(e2e_host, agent)

    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "error-agent", "test"):
        events.append(event)

    # Should have at least one error event
    error_events = [e for e in events if e["type"] == "error"]
    assert len(error_events) >= 1

    # Task state should be ERROR
    tasks = await e2e_host.task_repo.list()
    error_tasks = [t for t in tasks if "error-agent" in t.agent_name]
    assert len(error_tasks) >= 1
    assert error_tasks[0].state == "ERROR"

    server.should_exit = True


# ---------------------------------------------------------------------------
# Task 9.3 — Upstream connection refused yields error event
# ---------------------------------------------------------------------------

async def test_upstream_connection_refused(e2e_host):
    """Register agent at dead port; send_streaming should yield error event."""
    await e2e_host.register_fake_agent("dead-agent", "http://127.0.0.1:1")

    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "dead-agent", "test"):
        events.append(event)

    error_events = [e for e in events if e["type"] == "error"]
    assert len(error_events) >= 1


# ---------------------------------------------------------------------------
# Task 9.4 — Malformed skills_json gracefully handled
# ---------------------------------------------------------------------------

async def test_malformed_skills_json(e2e_host):
    """Agent with invalid skills_json should show skills=[] via API."""
    await e2e_host.registry._repo.upsert(AgentRecord(
        name="bad-skills",
        type="fake",
        url="http://localhost:1",
        port=0,
        skills_json="not valid json{{",
        status="connected",
    ))

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200
    agents = resp.json()
    bad = next(a for a in agents if a["name"] == "bad-skills")
    assert bad["skills"] == []


# ---------------------------------------------------------------------------
# Task 9.5 — Task-only mode returns "(empty)"
# ---------------------------------------------------------------------------

async def test_task_no_text_response(e2e_host):
    """Agent in task_only mode should result in send() returning '(empty)'."""
    agent = FakeAgent(name="empty-agent", mode="task_only")
    info, server = await start_custom_agent(e2e_host, agent)

    result = await e2e_host.message_bus.send("sender", "empty-agent", "test")
    assert result == "(empty)"

    server.should_exit = True


# ---------------------------------------------------------------------------
# Task 9.6 — Concurrent requests
# ---------------------------------------------------------------------------

async def test_concurrent_requests(e2e_host, fake_agent):
    """3 concurrent messages should all succeed with echo responses."""
    async def send_msg(n: int) -> str:
        return await e2e_host.message_bus.send("user", "agent-a", f"msg-{n}")

    results = await asyncio.gather(send_msg(1), send_msg(2), send_msg(3))
    for i, r in enumerate(results, 1):
        assert f"echo: msg-{i}" in r

    assert len(fake_agent.received_messages) == 3


# ---------------------------------------------------------------------------
# Task 9.7 — Self-messaging
# ---------------------------------------------------------------------------

async def test_self_messaging(e2e_host, fake_agent):
    """Agent sending message to itself should succeed."""
    result = await e2e_host.message_bus.send("agent-a", "agent-a", "self-message")
    assert "echo: self-message" in result

    tasks = await e2e_host.task_repo.list()
    self_tasks = [t for t in tasks if "agent-a->agent-a" in t.agent_name]
    assert len(self_tasks) >= 1


# ---------------------------------------------------------------------------
# Task 9.8 — Disconnect nonexistent agent does not raise
# ---------------------------------------------------------------------------

async def test_disconnect_nonexistent_agent(e2e_host):
    """disconnect_agent on a nonexistent name should return True."""
    result = await e2e_host.registry.disconnect_agent("ghost-agent")
    assert result is True
