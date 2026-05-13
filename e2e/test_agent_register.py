"""E2E tests for agent self-registration via the Host register endpoint."""

from __future__ import annotations

import httpx
import pytest

from e2e.conftest import _start_server
from e2e.fake_agent import FakeAgent

pytestmark = pytest.mark.asyncio


async def test_agent_self_register_via_api(e2e_host):
    """Start a FakeAgent with card endpoint, register via Host API, verify connected."""
    agent = FakeAgent(name="register-test", mode="echo")
    url, server = await _start_server(agent.app)

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.post("/api/agents/register", json={
            "name": "register-test",
            "type": "helloworld",
            "port": 0,
            "url": url,
            "skills": [{"id": "echo", "name": "Echo"}],
        })

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["name"] == "register-test"
    assert data["status"] == "connected"

    # Verify agent appears in list
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        list_resp = await client.get("/api/agents")

    assert list_resp.status_code == 200
    agents = list_resp.json()
    names = [a["name"] for a in agents]
    assert "register-test" in names

    server.should_exit = True


async def test_agent_register_duplicate_name(e2e_host):
    """Register agent, then try again with same name — should get 409."""
    agent = FakeAgent(name="dup-test", mode="echo")
    url, server = await _start_server(agent.app)

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        r1 = await client.post("/api/agents/register", json={
            "name": "dup-test",
            "type": "helloworld",
            "port": 0,
            "url": url,
            "skills": [],
        })
        assert r1.status_code == 200

        r2 = await client.post("/api/agents/register", json={
            "name": "dup-test",
            "type": "helloworld",
            "port": 0,
            "url": url,
            "skills": [],
        })
        assert r2.status_code == 409
        assert "already registered" in r2.json()["error"]

    server.should_exit = True


async def test_agent_register_unreachable(e2e_host):
    """Register with a URL that has no agent — should get 400."""
    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        resp = await client.post("/api/agents/register", json={
            "name": "unreachable-test",
            "type": "helloworld",
            "port": 0,
            "url": "http://127.0.0.1:59999",
            "skills": [],
        })

    assert resp.status_code == 400
    assert "Cannot fetch agent card" in resp.json()["error"]


async def test_agent_register_then_send_message(e2e_host):
    """Register a fake agent, then send a message through the Host proxy."""
    agent = FakeAgent(name="msg-test", mode="echo")
    url, server = await _start_server(agent.app)

    async with httpx.AsyncClient(base_url=e2e_host.base_url, timeout=10.0) as client:
        reg = await client.post("/api/agents/register", json={
            "name": "msg-test",
            "type": "helloworld",
            "port": 0,
            "url": url,
            "skills": [],
        })
    assert reg.status_code == 200

    result = await e2e_host.message_bus.send("user", "msg-test", "hello register")
    assert "echo: hello register" in result

    server.should_exit = True
