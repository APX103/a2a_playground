"""TC-14~17: A2A JSON-RPC protocol tests (direct agent access)."""

from __future__ import annotations

import json
from uuid import uuid4

import httpx
import pytest

from e2e.agents.conftest import (
    extract_artifact_text,
    extract_task_id,
    send_jsonrpc,
    send_sse_message,
)

pytestmark = [pytest.mark.real_llm, pytest.mark.asyncio]

A2A_V1_HEADER = {"a2a-version": "1.0"}


# ---------------------------------------------------------------------------
# TC-14: Non-streaming SendMessage
# ---------------------------------------------------------------------------


async def test_non_streaming_send_message(helloworld_agents):
    """POST method='SendMessage' (not SendStreamingMessage) directly to agent-a."""
    _host_info, url_a, _url_b = helloworld_agents

    payload = {
        "jsonrpc": "2.0",
        "id": "tc14",
        "method": "SendMessage",
        "params": {
            "message": {
                "message_id": str(uuid4()),
                "role": "ROLE_USER",
                "parts": [{"text": "你好"}],
            },
        },
    }

    async with httpx.AsyncClient(base_url=url_a, timeout=60.0) as client:
        resp = await client.post("/", json=payload, headers=A2A_V1_HEADER)
    resp.raise_for_status()
    body = resp.json()

    assert "result" in body, f"Expected 'result' key, got: {body}"
    assert "error" not in body, f"Unexpected 'error' key: {body}"

    result = body["result"]
    has_task = "task" in result
    has_message = "message" in result
    assert has_task or has_message, (
        f"Expected 'task' or 'message' in result, got keys: {list(result.keys())}"
    )


# ---------------------------------------------------------------------------
# TC-15: GetTask after creating a task via SSE
# ---------------------------------------------------------------------------


async def test_get_task_after_message(helloworld_agents):
    """Create a task via SSE streaming, then fetch it with GetTask."""
    _host_info, url_a, _url_b = helloworld_agents

    # Step 1: send a streaming message directly to agent-a to create a task.
    sse_payload = {
        "jsonrpc": "2.0",
        "id": "tc15",
        "method": "SendStreamingMessage",
        "params": {
            "message": {
                "message_id": str(uuid4()),
                "role": "ROLE_USER",
                "parts": [{"text": "ping"}],
            },
        },
    }

    task_id: str | None = None
    async with httpx.AsyncClient(base_url=url_a, timeout=60.0) as client:
        async with client.stream(
            "POST",
            "/",
            json=sse_payload,
            headers={**A2A_V1_HEADER, "Accept": "text/event-stream"},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[len("data:"):]
                if not data_str:
                    continue
                try:
                    rpc = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                result = rpc.get("result", {})
                if not result:
                    continue
                tid = result.get("task", {}).get("id")
                if tid:
                    task_id = str(tid)
                    break

    assert task_id is not None, "Could not extract task_id from SSE stream"

    # Step 2: call GetTask on agent-a directly.
    get_task_payload = {
        "jsonrpc": "2.0",
        "id": "tc15-get",
        "method": "GetTask",
        "params": {"id": task_id},
    }

    async with httpx.AsyncClient(base_url=url_a, timeout=30.0) as client:
        resp = await client.post("/", json=get_task_payload, headers=A2A_V1_HEADER)
    resp.raise_for_status()
    body = resp.json()

    assert "result" in body, f"Expected 'result' key, got: {body}"

    task = body["result"]
    assert task.get("id") == task_id, (
        f"Task id mismatch: expected {task_id}, got {task.get('id')}"
    )

    state = task.get("status", {}).get("state", "")
    assert state, f"Task status.state should not be empty, got: {task}"


# ---------------------------------------------------------------------------
# TC-16: CancelTask not supported
# ---------------------------------------------------------------------------


async def test_cancel_task_not_supported(helloworld_agents):
    """CancelTask on a real task should return an error (not supported by helloworld agent)."""
    _host_info, url_a, _url_b = helloworld_agents

    # Step 1: create a task via streaming
    sse_payload = {
        "jsonrpc": "2.0",
        "id": "tc16-create",
        "method": "SendStreamingMessage",
        "params": {
            "message": {
                "message_id": str(uuid4()),
                "role": "ROLE_USER",
                "parts": [{"text": "hello"}],
            },
        },
    }

    task_id: str | None = None
    async with httpx.AsyncClient(base_url=url_a, timeout=60.0) as client:
        async with client.stream(
            "POST",
            "/",
            json=sse_payload,
            headers={**A2A_V1_HEADER, "Accept": "text/event-stream"},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[len("data:"):]
                if not data_str:
                    continue
                try:
                    rpc = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                result = rpc.get("result", {})
                if not result:
                    continue
                tid = result.get("task", {}).get("id")
                if tid:
                    task_id = str(tid)
                    break

    assert task_id is not None, "Could not create a task for cancel test"

    # Step 2: cancel the task
    payload = {
        "jsonrpc": "2.0",
        "id": "tc16",
        "method": "CancelTask",
        "params": {"id": task_id},
    }

    async with httpx.AsyncClient(base_url=url_a, timeout=30.0) as client:
        resp = await client.post("/", json=payload, headers=A2A_V1_HEADER)
    resp.raise_for_status()
    body = resp.json()

    assert "error" in body, f"Expected 'error' key in response, got: {body}"


# ---------------------------------------------------------------------------
# TC-17: Direct agent access bypasses Host task tracking
# ---------------------------------------------------------------------------


async def test_direct_agent_access(helloworld_agents):
    """Send SSE directly to agent-a; verify Host does NOT track the task."""
    host_info, url_a, _url_b = helloworld_agents

    direct_payload = {
        "jsonrpc": "2.0",
        "id": "tc17",
        "method": "SendStreamingMessage",
        "params": {
            "message": {
                "message_id": str(uuid4()),
                "role": "ROLE_USER",
                "parts": [{"text": "hello direct"}],
            },
        },
    }

    events: list[dict] = []
    async with httpx.AsyncClient(base_url=url_a, timeout=60.0) as client:
        async with client.stream(
            "POST",
            "/",
            json=direct_payload,
            headers={**A2A_V1_HEADER, "Accept": "text/event-stream"},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[len("data:"):]
                if not data_str:
                    continue
                try:
                    rpc = json.loads(data_str)
                    result = rpc.get("result", {})
                    if result:
                        events.append(result)
                except json.JSONDecodeError:
                    pass

    # Assert: has a task event.
    task_id = extract_task_id(events)
    assert task_id is not None, "Expected a task event from direct agent access"

    # Assert: artifact text is non-empty.
    artifact_text = extract_artifact_text(events)
    assert artifact_text.strip(), "Expected non-empty artifact text"

    # Assert: Host's GET /api/tasks does not contain "hello direct" in any local_task_id.
    async with httpx.AsyncClient(base_url=host_info.base_url, timeout=10.0) as client:
        resp = await client.get("/api/tasks")
    resp.raise_for_status()
    tasks = resp.json()
    for task in tasks:
        local_tid = task.get("local_task_id", "")
        assert "hello direct" not in local_tid, (
            f"Host should not track direct-agent tasks, but found '{local_tid}'"
        )
