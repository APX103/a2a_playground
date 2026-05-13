"""E2E tests for agent card and skills discovery (TC-08 ~ TC-11).

These tests do NOT call LLM -- they only hit discovery endpoints.  They use
the ``helloworld_agents`` fixture which depends on ``llm_available``, so the
``real_llm`` marker is kept for consistency.
"""

from __future__ import annotations

import httpx
import pytest

pytestmark = [pytest.mark.real_llm, pytest.mark.asyncio]


# ---------------------------------------------------------------------------
# TC-08: agent-a card via .well-known/agent.json
# ---------------------------------------------------------------------------


async def test_agent_a_card(helloworld_agents):
    """GET {url_a}/.well-known/agent.json -- verify card fields and skills."""
    host_info, url_a, _url_b = helloworld_agents

    async with httpx.AsyncClient(base_url=url_a, timeout=10.0) as client:
        resp = await client.get("/.well-known/agent-card.json")
    assert resp.status_code == 200

    card = resp.json()
    assert card["name"] == "agent-a"
    assert card["version"] == "0.1.0"
    assert card["capabilities"]["streaming"] is True

    skill_ids = [s["id"] for s in card.get("skills", [])]
    assert "chat" in skill_ids
    assert "relay_to_agent" in skill_ids


# ---------------------------------------------------------------------------
# TC-09: agent-b card skills via .well-known/agent.json
# ---------------------------------------------------------------------------


async def test_agent_b_card_skills(helloworld_agents):
    """GET {url_b}/.well-known/agent.json -- agent-b has chat but NOT relay."""
    _host_info, _url_a, url_b = helloworld_agents

    async with httpx.AsyncClient(base_url=url_b, timeout=10.0) as client:
        resp = await client.get("/.well-known/agent-card.json")
    assert resp.status_code == 200

    card = resp.json()
    skill_ids = [s["id"] for s in card.get("skills", [])]
    assert "chat" in skill_ids
    assert "relay_to_agent" not in skill_ids


# ---------------------------------------------------------------------------
# TC-10: Host discovery lists agents
# ---------------------------------------------------------------------------


async def test_host_discovery_lists_agents(helloworld_agents):
    """GET /api/agents -- both agents present, connected, with correct skills."""
    host_info, _url_a, _url_b = helloworld_agents

    async with httpx.AsyncClient(base_url=host_info.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents")
    assert resp.status_code == 200

    agents = resp.json()
    by_name = {a["name"]: a for a in agents}
    assert "agent-a" in by_name
    assert "agent-b" in by_name

    # Both connected
    assert by_name["agent-a"]["status"] == "connected"
    assert by_name["agent-b"]["status"] == "connected"

    # Skills -- agent-a
    a_skill_ids = [s["id"] for s in by_name["agent-a"].get("skills", [])]
    assert "chat" in a_skill_ids
    assert "relay_to_agent" in a_skill_ids

    # Skills -- agent-b
    b_skill_ids = [s["id"] for s in by_name["agent-b"].get("skills", [])]
    assert "chat" in b_skill_ids
    assert "relay_to_agent" not in b_skill_ids


# ---------------------------------------------------------------------------
# TC-11: Host agent detail
# ---------------------------------------------------------------------------


async def test_host_agent_detail(helloworld_agents):
    """GET /api/agents/agent-a -- full detail with name, version, description, skills."""
    host_info, _url_a, _url_b = helloworld_agents

    async with httpx.AsyncClient(base_url=host_info.base_url, timeout=10.0) as client:
        resp = await client.get("/api/agents/agent-a")
    assert resp.status_code == 200

    data = resp.json()
    assert data["name"] == "agent-a"
    assert data["version"] == "0.1.0"
    assert isinstance(data["description"], str) and len(data["description"]) > 0

    skill_ids = [s["id"] for s in data.get("skills", [])]
    assert "chat" in skill_ids
    assert "relay_to_agent" in skill_ids
