"""E2E tests for registry: agent registration, disconnection, reconnection."""

from __future__ import annotations

import httpx
import pytest

from e2e.conftest import start_custom_agent
from e2e.fake_agent import FakeAgent


pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Task 8.1 — Register agent
# ---------------------------------------------------------------------------

async def test_register_agent(e2e_host, fake_agent):
    """Register agent-a, verify get_client, get_agent status, and API listing."""
    # Agent was auto-registered by the fake_agent fixture
    conn = e2e_host.registry.get_client("agent-a")
    assert conn is not None

    record = await e2e_host.registry.get_agent("agent-a")
    assert record is not None
    assert record.status == "connected"

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200
    agents = resp.json()
    names = [a["name"] for a in agents]
    assert "agent-a" in names


# ---------------------------------------------------------------------------
# Task 8.2 — Disconnect agent
# ---------------------------------------------------------------------------

async def test_disconnect_agent(e2e_host, fake_agent):
    """Register then disconnect agent; verify client is None, record persists."""
    await e2e_host.registry.disconnect_agent("agent-a")

    conn = e2e_host.registry.get_client("agent-a")
    assert conn is None

    record = await e2e_host.registry.get_agent("agent-a")
    assert record is not None
    assert record.status == "disconnected"


# ---------------------------------------------------------------------------
# Task 8.3 — Reconnect agent
# ---------------------------------------------------------------------------

async def test_reconnect_agent(e2e_host, fake_agent):
    """Disconnect then re-register agent; verify connection and messaging."""
    await e2e_host.registry.disconnect_agent("agent-a")

    conn = e2e_host.registry.get_client("agent-a")
    assert conn is None

    # Re-register with the same URL
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)

    conn = e2e_host.registry.get_client("agent-a")
    assert conn is not None

    record = await e2e_host.registry.get_agent("agent-a")
    assert record is not None
    assert record.status == "connected"

    result = await e2e_host.message_bus.send("user", "agent-a", "reconnect test")
    assert "echo: reconnect test" in result


# ---------------------------------------------------------------------------
# Task 8.4 — Register multiple agents
# ---------------------------------------------------------------------------

async def test_register_multiple_agents(e2e_host, fake_agent_multi):
    """Register agent-a and agent-b; verify list_agents returns 2."""
    agents = await e2e_host.registry.list_agents()
    names = [a.name for a in agents]
    assert "agent-a" in names
    assert "agent-b" in names
    assert len(agents) == 2


# ---------------------------------------------------------------------------
# Task 8.5 — Duplicate registration
# ---------------------------------------------------------------------------

async def test_duplicate_registration(e2e_host, fake_agent):
    """Register agent-a twice with same URL; verify only 1 record in DB."""
    # Already registered by fixture; register again
    await e2e_host.register_fake_agent("agent-a", fake_agent.url)

    agents = await e2e_host.registry.list_agents()
    agent_a_records = [a for a in agents if a.name == "agent-a"]
    assert len(agent_a_records) == 1


# ---------------------------------------------------------------------------
# Task 8.6 — Register from config (retry concept)
# ---------------------------------------------------------------------------

async def test_register_from_config_retry(e2e_host):
    """Agent rejects first 2 requests with 503; after draining, messaging works."""
    agent = FakeAgent(name="retry-agent", mode="echo")
    agent.set_reject_until(2)
    info, server = await start_custom_agent(e2e_host, agent)

    # Drain the 2 rejection requests directly so the agent is ready
    async with httpx.AsyncClient(timeout=10.0) as http:
        r1 = await http.post(info.url, json={"jsonrpc": "2.0", "id": "drain-1",
                                              "method": "m", "params": {}})
        assert r1.status_code == 503
        r2 = await http.post(info.url, json={"jsonrpc": "2.0", "id": "drain-2",
                                              "method": "m", "params": {}})
        assert r2.status_code == 503

    conn = e2e_host.registry.get_client("retry-agent")
    assert conn is not None

    result = await e2e_host.message_bus.send("user", "retry-agent", "after retry")
    assert "echo: after retry" in result

    server.should_exit = True
