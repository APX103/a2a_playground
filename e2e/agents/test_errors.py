"""TC-12~13: Error handling tests (require live LLM)."""

from __future__ import annotations

import json

import httpx
import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    send_sse_message,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.real_llm]


# ---------------------------------------------------------------------------
# TC-12: relay to nonexistent agent
# ---------------------------------------------------------------------------

async def test_relay_to_nonexistent_agent(helloworld_agents):
    """Agent-a tries to relay a message to agent-nonexistent; expect error in artifact."""
    host_info, agent_a_url, agent_b_url = helloworld_agents
    base_url = host_info.base_url

    events = await send_sse_message(
        base_url, "agent-a", "联系 agent-nonexistent 问好", timeout=60.0
    )

    # Artifact text should indicate the agent was not found
    artifact_text = extract_artifact_text(events).lower()
    assert any(
        kw in artifact_text for kw in ("not found", "不存在", "error", "agent-nonexistent")
    ), (
        f"Expected error indication in artifact, got: {artifact_text!r}"
    )


# ---------------------------------------------------------------------------
# TC-13: no agent registered
# ---------------------------------------------------------------------------

async def test_no_agent_registered(real_host):
    """POST to a nonexistent agent on a bare Host (no agents registered)."""
    payload = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "SendStreamingMessage",
        "params": {
            "message": {
                "message_id": "test-no-agent-001",
                "role": "ROLE_USER",
                "parts": [{"text": "hello"}],
            },
        },
    }

    async with httpx.AsyncClient(base_url=real_host.base_url, timeout=10.0) as client:
        resp = await client.post(
            "/agent/agent-a",
            json=payload,
            headers={"Accept": "text/event-stream"},
        )

    assert resp.status_code != 200, (
        f"Expected non-200 status for unregistered agent, got: {resp.status_code}"
    )
