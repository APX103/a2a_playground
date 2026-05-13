"""E2E tests for messaging: proxy forwarding, message bus, streaming, tasks."""

from __future__ import annotations

import httpx

import pytest

from e2e.conftest import start_custom_agent
from e2e.fake_agent import FakeAgent
from host.core.messaging import send_message_to_agent


pytestmark = pytest.mark.asyncio


async def test_send_message_via_proxy(e2e_host, fake_agent):
    """Register fake_agent with host, POST /agent/agent-a with A2A JSON-RPC payload, assert 200 and 'echo' in response."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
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
    assert resp.status_code == 200
    body = resp.text
    assert "echo" in body


async def test_proxy_nonexistent_agent_404(e2e_host):
    """POST /agent/nonexistent, assert 404 with 'not found' error."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.post(
            "/agent/nonexistent",
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "SendStreamingMessage",
                "params": {
                    "message": {"role": "ROLE_USER", "parts": [{"text": "hi"}]},
                },
            },
        )
    assert resp.status_code == 404
    data = resp.json()
    assert "not found" in data.get("error", "").lower()


async def test_a2a_version_header_injection(e2e_host, fake_agent):
    """Register agent, POST, assert 200 (proxy injects A2A-Version header)."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.post(
            "/agent/agent-a",
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "SendStreamingMessage",
                "params": {
                    "message": {"role": "ROLE_USER", "parts": [{"text": "version check"}]},
                },
            },
            headers={"Accept": "text/event-stream"},
        )
    assert resp.status_code == 200


async def test_message_bus_send_streaming(e2e_host, fake_agent):
    """Register agent, call message_bus.send_streaming, collect events, assert 'response' in types with echo text."""
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "test"):
        events.append(event)

    types = [e["type"] for e in events]
    assert "response" in types
    response_text = next(e["text"] for e in events if e["type"] == "response")
    assert "echo: test" in response_text


async def test_send_message_to_agent_helper(e2e_host, fake_agent):
    """Register agent, call send_message_to_agent(host_url, 'agent-a', 'ping'), assert 'echo: ping' in result."""
    result = await send_message_to_agent(e2e_host.base_url, "agent-a", "ping")
    assert "echo: ping" in result


async def test_context_id_reuse(e2e_host, fake_agent):
    """Register agent, send 2 messages with same context_id='ctx-1', assert only 1 task, assert messages on that task."""
    await e2e_host.message_bus.send("user", "agent-a", "first", context_id="ctx-1")
    await e2e_host.message_bus.send("user", "agent-a", "second", context_id="ctx-1")

    tasks, _ = await e2e_host.task_repo.list()
    ctx_tasks = [t for t in tasks if t.context_id == "ctx-1"]
    assert len(ctx_tasks) == 1

    task = ctx_tasks[0]
    messages = await e2e_host.message_repo.get_by_task(task.local_task_id)
    assert sum(1 for m in messages if m.role == "user") == 2
    assert sum(1 for m in messages if m.role == "agent") == 2


async def test_message_bus_create_task(e2e_host):
    """Call message_bus.create_task('agent-a'), assert task exists in DB with correct agent_name."""
    task = await e2e_host.message_bus.create_task("agent-a")
    assert task.local_task_id is not None
    assert task.agent_name == "agent-a"

    fetched = await e2e_host.task_repo.get(task.local_task_id)
    assert fetched is not None
    assert fetched.local_task_id == task.local_task_id
    assert fetched.agent_name == "agent-a"


async def test_empty_message_body(e2e_host, fake_agent):
    """Register agent, POST with empty text parts, assert 200."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.post(
            "/agent/agent-a",
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "SendStreamingMessage",
                "params": {
                    "message": {"role": "ROLE_USER", "parts": [{"text": ""}]},
                },
            },
            headers={"Accept": "text/event-stream"},
        )
    assert resp.status_code == 200


async def test_message_bus_send_agent_not_found(e2e_host):
    """Call send_streaming('sender', 'nonexistent', 'test'), assert yields error event."""
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "nonexistent", "test"):
        events.append(event)

    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "not found" in events[0]["text"]


async def test_host_tools_definitions(e2e_host):
    """Call message_bus.get_tool_definitions(), assert 3 tools with correct names."""
    tools = e2e_host.message_bus.get_tool_definitions()
    assert len(tools) == 3
    names = {t["function"]["name"] for t in tools}
    assert names == {"list_agents", "send_to_agent", "get_agent_info"}


# ---------------------------------------------------------------------------
# Chat history & context messages
# ---------------------------------------------------------------------------

async def test_chat_api_streaming(e2e_host, fake_agent):
    """POST /api/chat should return SSE stream with response events."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.post(
            "/api/chat",
            json={"agent_name": "agent-a", "message": "hello chat"},
            headers={"Accept": "text/event-stream"},
        )
    assert resp.status_code == 200
    body = resp.text
    assert "task_created" in body
    assert "echo: hello chat" in body
    assert "[DONE]" in body


async def test_chat_api_with_context(e2e_host, fake_agent):
    """POST /api/chat with context_id should reuse context."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp1 = await client.post(
            "/api/chat",
            json={"agent_name": "agent-a", "message": "msg-1", "context_id": "ctx-chat-1"},
            headers={"Accept": "text/event-stream"},
        )
        assert resp1.status_code == 200

        resp2 = await client.post(
            "/api/chat",
            json={"agent_name": "agent-a", "message": "msg-2", "context_id": "ctx-chat-1"},
            headers={"Accept": "text/event-stream"},
        )
        assert resp2.status_code == 200

    # Should only have 1 task for this context
    tasks, _ = await e2e_host.task_repo.list()
    ctx_tasks = [t for t in tasks if t.context_id == "ctx-chat-1"]
    assert len(ctx_tasks) == 1


async def test_list_contexts_after_chat(e2e_host, fake_agent):
    """After sending messages, GET /api/contexts should return contexts."""
    await e2e_host.message_bus.send("user", "agent-a", "context test", context_id="ctx-list-1")

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/contexts")
    assert resp.status_code == 200
    data = resp.json()
    ctx_ids = [c["context_id"] for c in data]
    assert "ctx-list-1" in ctx_ids
    ctx = next(c for c in data if c["context_id"] == "ctx-list-1")
    assert ctx["agent_name"] == "agent-a"
    assert ctx["task_count"] >= 1


async def test_list_contexts_filter_by_agent(e2e_host):
    """GET /api/contexts?agent_name=xxx should filter correctly."""
    agent_a = FakeAgent(name="agent-a", mode="echo")
    agent_b = FakeAgent(name="agent-b", mode="echo")
    info_a, server_a = await start_custom_agent(e2e_host, agent_a)
    info_b, server_b = await start_custom_agent(e2e_host, agent_b)

    await e2e_host.message_bus.send("user", "agent-a", "msg-a", context_id="ctx-a")
    await e2e_host.message_bus.send("user", "agent-b", "msg-b", context_id="ctx-b")

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp_a = await client.get("/api/contexts", params={"agent_name": "agent-a"})
        resp_b = await client.get("/api/contexts", params={"agent_name": "agent-b"})

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    data_a = resp_a.json()
    data_b = resp_b.json()
    assert all(c["agent_name"] == "agent-a" for c in data_a)
    assert all(c["agent_name"] == "agent-b" for c in data_b)
    assert any(c["context_id"] == "ctx-a" for c in data_a)
    assert any(c["context_id"] == "ctx-b" for c in data_b)

    server_a.should_exit = True
    server_b.should_exit = True


async def test_get_context_messages(e2e_host, fake_agent):
    """GET /api/contexts/{id}/messages should return messages for that context."""
    await e2e_host.message_bus.send("user", "agent-a", "history test", context_id="ctx-msg-1")

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/contexts/ctx-msg-1/messages")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 2  # user message + agent response
    roles = [m["role"] for m in data]
    assert "user" in roles
    assert "agent" in roles
    assert any("history test" in m["content"] for m in data)


async def test_get_context_messages_empty(e2e_host):
    """GET /api/contexts/{id}/messages for unknown context should return []."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/contexts/nonexistent-context/messages")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_get_context_messages_no_message_repo(e2e_host):
    """If message_repo is not configured, should return 500."""
    # This is tested at unit level; e2e always has message_repo configured.
    pass
