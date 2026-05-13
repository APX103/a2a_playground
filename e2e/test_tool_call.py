"""E2E tests for tool calls: list_agents, send_to_agent, get_agent_info, error handling."""

from __future__ import annotations

import pytest

from e2e.conftest import start_custom_agent
from e2e.fake_agent import FakeAgent
from host.core.messaging import MessageBus


pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Task 6.1 — tool_call mode: list_agents
# ---------------------------------------------------------------------------

async def test_tool_call_list_agents(e2e_host, fake_agent):
    """tool_call agent with list_agents should return agent listing text."""
    tool_agent = FakeAgent(
        name="tool-agent",
        mode="tool_call",
        host_url=e2e_host.base_url,
        tool_call_type="list_agents",
    )
    info, server = await start_custom_agent(e2e_host, tool_agent)

    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "tool-agent", "list"):
        events.append(event)

    response_text = "".join(e.get("text", "") for e in events)
    assert "list_agents" in response_text
    assert "agent-a" in response_text

    server.should_exit = True


# ---------------------------------------------------------------------------
# Task 6.2 — tool_call mode: send_to_agent
# ---------------------------------------------------------------------------

async def test_tool_call_send_to_agent(e2e_host):
    """tool_call agent with send_to_agent should cause target agent to receive a message."""
    # Register 2 echo agents
    agent_a = FakeAgent(name="agent-a", mode="echo")
    agent_b = FakeAgent(name="agent-b", mode="echo")
    info_a, server_a = await start_custom_agent(e2e_host, agent_a)
    info_b, server_b = await start_custom_agent(e2e_host, agent_b)

    # Create tool_call agent that sends to agent-b
    relay = FakeAgent(
        name="relay",
        mode="tool_call",
        host_url=e2e_host.base_url,
        tool_call_type="send_to_agent",
        tool_call_target="agent-b",
    )
    relay_info, relay_server = await start_custom_agent(e2e_host, relay)

    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "relay", "talk to B"):
        events.append(event)

    response_text = "".join(e.get("text", "") for e in events)
    assert "send_to_agent" in response_text
    assert "agent-b" in response_text

    # Verify agent-b received the forwarded message
    assert len(info_b.received_messages) >= 1

    server_a.should_exit = True
    server_b.should_exit = True
    relay_server.should_exit = True


# ---------------------------------------------------------------------------
# Task 6.3 — tool_call mode: get_agent_info
# ---------------------------------------------------------------------------

async def test_tool_call_get_agent_info(e2e_host, fake_agent):
    """tool_call agent with get_agent_info should return info about the target agent."""
    tool_agent = FakeAgent(
        name="info-agent",
        mode="tool_call",
        host_url=e2e_host.base_url,
        tool_call_type="get_agent_info",
        tool_call_target="agent-a",
    )
    info, server = await start_custom_agent(e2e_host, tool_agent)

    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "info-agent", "info"):
        events.append(event)

    response_text = "".join(e.get("text", "") for e in events)
    assert "agent-a" in response_text

    server.should_exit = True


# ---------------------------------------------------------------------------
# Task 6.4 — tool_call mode: send_to_agent with nonexistent target
# ---------------------------------------------------------------------------

async def test_tool_call_nonexistent_agent_error(e2e_host):
    """tool_call agent targeting a nonexistent agent should return error info."""
    tool_agent = FakeAgent(
        name="bad-tool-agent",
        mode="tool_call",
        host_url=e2e_host.base_url,
        tool_call_type="send_to_agent",
        tool_call_target="nonexistent",
    )
    info, server = await start_custom_agent(e2e_host, tool_agent)

    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "bad-tool-agent", "fail"):
        events.append(event)

    response_text = "".join(e.get("text", "") for e in events)
    assert "error" in response_text.lower()

    server.should_exit = True


# ---------------------------------------------------------------------------
# Task 6.5 — handle_tool_call with no host
# ---------------------------------------------------------------------------

async def test_handle_tool_call_no_host():
    """handle_tool_call with empty host_url should return '(no host configured)'."""
    result = await MessageBus.handle_tool_call("list_agents", {}, host_url="")
    assert result == "(no host configured)"


# ---------------------------------------------------------------------------
# Task 6.6 — handle_tool_call with unknown tool
# ---------------------------------------------------------------------------

async def test_handle_tool_call_unknown_tool(e2e_host):
    """handle_tool_call with unknown tool name should return 'Unknown tool'."""
    result = await MessageBus.handle_tool_call(
        "nonexistent_tool", {}, host_url=e2e_host.base_url
    )
    assert "Unknown tool" in result
