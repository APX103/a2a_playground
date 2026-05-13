"""TC-01~04: Single-agent chat e2e tests (real LLM)."""

from __future__ import annotations

import asyncio

import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    extract_status_texts,
    extract_task_id,
    send_sse_message,
)

pytestmark = [pytest.mark.real_llm, pytest.mark.asyncio]


# ---------------------------------------------------------------------------
# TC-01: Basic single-agent chat
# ---------------------------------------------------------------------------


async def test_single_agent_basic_chat(helloworld_agents):
    """Send a greeting to agent-a; expect task, statusUpdate, and artifact."""
    host_info, _agent_a_url, _agent_b_url = helloworld_agents

    events = await send_sse_message(
        host_info.base_url, "agent-a", "Hello, how are you?"
    )

    # There must be a task event (contains a task ID).
    task_id = extract_task_id(events)
    assert task_id is not None, "Expected a task event with a task ID"

    # There must be at least one status update.
    statuses = extract_status_texts(events)
    assert len(statuses) > 0, "Expected at least one statusUpdate event"

    # There must be artifact text in the response.
    text = extract_artifact_text(events)
    assert text, "Expected non-empty artifact text"


# ---------------------------------------------------------------------------
# TC-02: Context continuity (memory across turns)
# ---------------------------------------------------------------------------


async def test_context_continuity(helloworld_agents):
    """First turn introduces the name 'Alice'; second turn recalls it."""
    host_info, _agent_a_url, _agent_b_url = helloworld_agents
    ctx_id = "ctx-memory-001"

    # Turn 1: introduce the name.
    events_1 = await send_sse_message(
        host_info.base_url, "agent-a", "我叫 Alice，请记住", context_id=ctx_id
    )
    text_1 = extract_artifact_text(events_1)
    assert text_1, "First turn should produce non-empty artifact text"

    # Turn 2: ask the agent to recall the name (same context_id).
    events_2 = await send_sse_message(
        host_info.base_url, "agent-a", "我叫什么名字？", context_id=ctx_id
    )
    text_2 = extract_artifact_text(events_2)
    assert text_2, "Second turn should produce non-empty artifact text"
    assert "alice" in text_2.lower(), (
        f"Expected 'alice' in second-turn response, got: {text_2!r}"
    )


# ---------------------------------------------------------------------------
# TC-03: Empty message returns error (A2A SDK rejects empty text)
# ---------------------------------------------------------------------------


async def test_empty_message(helloworld_agents):
    """An empty string message should be rejected by the A2A SDK."""
    host_info, _agent_a_url, _agent_b_url = helloworld_agents

    events = await send_sse_message(
        host_info.base_url, "agent-a", ""
    )

    # A2A SDK raises ValueError for empty message text, so no events expected
    task_id = extract_task_id(events)
    assert task_id is None, "Expected no task for empty message (SDK rejects it)"


# ---------------------------------------------------------------------------
# TC-04: Concurrent requests
# ---------------------------------------------------------------------------


async def test_concurrent_requests(helloworld_agents):
    """Two simultaneous requests with different context_ids both succeed."""
    host_info, _agent_a_url, _agent_b_url = helloworld_agents

    coro_a = send_sse_message(
        host_info.base_url,
        "agent-a",
        "What is the capital of France?",
        context_id="ctx-concurrent-a",
    )
    coro_b = send_sse_message(
        host_info.base_url,
        "agent-a",
        "What is the capital of Japan?",
        context_id="ctx-concurrent-b",
    )

    results = await asyncio.gather(coro_a, coro_b)

    for idx, events in enumerate(results):
        text = extract_artifact_text(events)
        assert text, f"Concurrent request {idx} should have non-empty artifact text"
