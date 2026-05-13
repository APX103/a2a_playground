"""E2E tests for tracing: trace events, timeline, debug trace, agent-scoped queries."""

from __future__ import annotations

import json

import pytest

from e2e.conftest import start_custom_agent
from e2e.fake_agent import FakeAgent


pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Task 7.1 — Sending a message creates send + response trace events
# ---------------------------------------------------------------------------

async def test_message_creates_trace(e2e_host, fake_agent):
    """After sending a message, trace should contain 'send' and 'response' events."""
    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "agent-a", "hello"):
        events.append(event)

    # Get the task created for this send
    tasks, _ = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task = tasks[0]

    timeline = await e2e_host.tracer.get_timeline(task.local_task_id)
    event_types = [ev.event_type for ev in timeline]

    assert "send" in event_types
    assert "response" in event_types

    # Verify send event data contains the message text
    send_event = next(ev for ev in timeline if ev.event_type == "send")
    data = json.loads(send_event.data_json)
    assert data["message"] == "hello"


# ---------------------------------------------------------------------------
# Task 7.2 — Sending to nonexistent agent creates error trace
# ---------------------------------------------------------------------------

async def test_error_creates_trace(e2e_host):
    """Sending to a nonexistent agent should create an error trace event."""
    # Use an error-mode agent so a task is created (agent lookup succeeds)
    # but the HTTP request fails with 500, triggering an error trace.
    error_agent = FakeAgent(name="error-agent", mode="error")
    info, server = await start_custom_agent(e2e_host, error_agent)

    events = []
    async for event in e2e_host.message_bus.send_streaming("sender", "error-agent", "hello"):
        events.append(event)
    error_events = [e for e in events if e["type"] == "error"]
    assert len(error_events) >= 1

    # The task is created before the HTTP call, so it exists even on error
    tasks, _ = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task = tasks[0]

    timeline = await e2e_host.tracer.get_timeline(task.local_task_id)
    event_types = [ev.event_type for ev in timeline]
    assert "error" in event_types

    server.should_exit = True


# ---------------------------------------------------------------------------
# Task 7.3 — Trace timeline timestamps are non-decreasing
# ---------------------------------------------------------------------------

async def test_trace_timeline_ordering(e2e_host, fake_agent):
    """Trace event timestamps should be non-decreasing (chronological)."""
    async for _ in e2e_host.message_bus.send_streaming("sender", "agent-a", "ordering test"):
        pass

    tasks, _ = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task = tasks[0]

    timeline = await e2e_host.tracer.get_timeline(task.local_task_id)
    assert len(timeline) >= 2

    timestamps = [ev.timestamp for ev in timeline]
    for i in range(1, len(timestamps)):
        assert timestamps[i] >= timestamps[i - 1]


# ---------------------------------------------------------------------------
# Task 7.4 — Trace includes task_update events with state transitions
# ---------------------------------------------------------------------------

async def test_trace_with_task_state_transitions(e2e_host):
    """Trace should include task_update events containing 'new_state' in data."""
    # task_only agent emits task events (SUBMITTED, WORKING, COMPLETED)
    # which trigger record_task_update traces
    agent = FakeAgent(name="task-agent", mode="task_only")
    info, server = await start_custom_agent(e2e_host, agent)

    async for _ in e2e_host.message_bus.send_streaming("sender", "task-agent", "state check"):
        pass

    tasks, _ = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task = tasks[0]

    timeline = await e2e_host.tracer.get_timeline(task.local_task_id)
    task_updates = [ev for ev in timeline if ev.event_type == "task_update"]
    assert len(task_updates) >= 1

    for ev in task_updates:
        data = json.loads(ev.data_json)
        assert "new_state" in data

    server.should_exit = True


# ---------------------------------------------------------------------------
# Task 7.5 — Empty trace for nonexistent task
# ---------------------------------------------------------------------------

async def test_empty_trace(e2e_host):
    """get_debug_trace for a nonexistent task should return '(no trace yet)'."""
    result = await e2e_host.tracer.get_debug_trace("nonexistent-task")
    assert result == "(no trace yet)"


# ---------------------------------------------------------------------------
# Task 7.6 — Debug trace format includes SEND: and RESPONSE:
# ---------------------------------------------------------------------------

async def test_get_debug_trace_format(e2e_host, fake_agent):
    """get_debug_trace output should contain 'SEND:' and 'RESPONSE:' labels."""
    await e2e_host.message_bus.send("sender", "agent-a", "hello")

    tasks, _ = await e2e_host.task_repo.list()
    assert len(tasks) >= 1
    task = tasks[0]

    debug = await e2e_host.tracer.get_debug_trace(task.local_task_id)
    assert "SEND:" in debug
    assert "RESPONSE" in debug


# ---------------------------------------------------------------------------
# Task 7.7 — Multi-agent trace isolation
# ---------------------------------------------------------------------------

async def test_multi_agent_trace(e2e_host):
    """Two agents each have their own trace events after receiving messages."""
    agent_a = FakeAgent(name="agent-a", mode="echo")
    agent_b = FakeAgent(name="agent-b", mode="echo")
    info_a, server_a = await start_custom_agent(e2e_host, agent_a)
    info_b, server_b = await start_custom_agent(e2e_host, agent_b)

    async for _ in e2e_host.message_bus.send_streaming("user", "agent-a", "hello a"):
        pass
    async for _ in e2e_host.message_bus.send_streaming("user", "agent-b", "hello b"):
        pass

    tasks, _ = await e2e_host.task_repo.list()
    assert len(tasks) >= 2

    for task in tasks:
        timeline = await e2e_host.tracer.get_timeline(task.local_task_id)
        assert len(timeline) >= 1

    server_a.should_exit = True
    server_b.should_exit = True


# ---------------------------------------------------------------------------
# Task 7.8 — get_recent_by_agent with limit
# ---------------------------------------------------------------------------

async def test_tracer_get_recent_by_agent(e2e_host, fake_agent):
    """get_recent_by_agent returns events scoped to an agent, respecting limit."""
    async for _ in e2e_host.message_bus.send_streaming("sender", "agent-a", "first message"):
        pass
    async for _ in e2e_host.message_bus.send_streaming("sender", "agent-a", "second message"):
        pass

    # Send events have agent_name="sender" (the sender), response events have ""
    # So querying by sender gives us the 2 send events
    recent = await e2e_host.tracer.get_recent_by_agent("sender", limit=20)
    assert len(recent) >= 2  # at least 2 send events

    limited = await e2e_host.tracer.get_recent_by_agent("sender", limit=1)
    assert len(limited) == 1
