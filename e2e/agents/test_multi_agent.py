"""TC-05~07: Multi-agent collaboration tests (require live LLM)."""

from __future__ import annotations

import httpx
import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    extract_task_id,
    send_sse_message,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.real_llm]


# ---------------------------------------------------------------------------
# TC-05: relay message to agent-b and verify answer
# ---------------------------------------------------------------------------

async def test_relay_message_to_agent_b(helloworld_agents):
    """Agent-a relays a math question to agent-b; verify answer in artifact."""
    host_info, agent_a_url, agent_b_url = helloworld_agents
    base_url = host_info.base_url

    events = await send_sse_message(
        base_url, "agent-a", "问 agent-b：2+2 等于几？", timeout=90.0
    )

    # Final artifact should contain "4" or "四" (agent-b's answer)
    artifact_text = extract_artifact_text(events)
    assert "4" in artifact_text or "四" in artifact_text, (
        f"Expected '4' or '四' in artifact, got: {artifact_text!r}"
    )


# ---------------------------------------------------------------------------
# TC-06: chain-call agent-b for a joke
# ---------------------------------------------------------------------------

async def test_chain_call_agent_b_joke(helloworld_agents):
    """Agent-a contacts agent-b and asks it to tell a joke."""
    host_info, agent_a_url, agent_b_url = helloworld_agents
    base_url = host_info.base_url

    events = await send_sse_message(
        base_url, "agent-a", "联系 agent-b 让它说个笑话", timeout=90.0
    )

    # Final artifact text should be non-empty (contains joke from agent-b)
    artifact_text = extract_artifact_text(events)
    assert artifact_text.strip(), "Expected non-empty artifact text"


# ---------------------------------------------------------------------------
# TC-07: multi-agent tool call produces response
# ---------------------------------------------------------------------------

async def test_tool_call_trace(helloworld_agents):
    """Verify multi-agent relay produces a non-empty artifact response."""
    host_info, agent_a_url, agent_b_url = helloworld_agents
    base_url = host_info.base_url

    events = await send_sse_message(
        base_url, "agent-a", "问 agent-b 今天的日期", timeout=90.0
    )

    # Should get a task event
    task_id = extract_task_id(events)
    assert task_id, "Could not extract task_id from events"

    # Should get artifact text with agent-b's response
    artifact_text = extract_artifact_text(events)
    assert artifact_text.strip(), (
        f"Expected non-empty artifact text from multi-agent relay"
    )
