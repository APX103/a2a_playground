"""Tests for data layer: database, models, repositories."""

import pytest
import pytest_asyncio

from host.data.models import AgentRecord, TaskRecord, MessageRecord, TraceEvent


# ── Models ──────────────────────────────────────────────────────────────────


class TestModels:
    def test_agent_record_defaults(self):
        r = AgentRecord(name="a", type="helloworld", url="http://x", port=10001)
        assert r.status == "disconnected"
        assert r.skills_json == "[]"
        assert r.connected_at is None
        assert r.error_message is None

    def test_task_record_defaults(self):
        t = TaskRecord(local_task_id="t1", agent_name="agent-a")
        assert t.state == "PENDING"
        assert t.server_task_id is None
        assert t.context_id is None

    def test_message_record_defaults(self):
        m = MessageRecord(task_id="t1", role="user", content="hello")
        assert m.timestamp is None

    def test_trace_event_defaults(self):
        e = TraceEvent(task_id="t1", event_type="send", agent_name="a")
        assert e.data_json == "{}"
        assert e.target_agent is None
        assert e.duration_ms is None
        assert e.context_id is None


# ── AgentRepo ─────────────────────────────────────────────────────────────


class TestAgentRepo:
    @pytest.mark.asyncio
    async def test_upsert_and_get(self, repos):
        repo = repos["agent"]
        await repo.upsert(AgentRecord(name="agent-a", type="helloworld", url="http://localhost:10001", port=10001))
        r = await repo.get("agent-a")
        assert r is not None
        assert r.name == "agent-a"
        assert r.type == "helloworld"
        assert r.status == "disconnected"

    @pytest.mark.asyncio
    async def test_upsert_conflict_updates(self, repos):
        repo = repos["agent"]
        await repo.upsert(AgentRecord(name="a", type="helloworld", url="http://old", port=1))
        await repo.upsert(AgentRecord(name="a", type="bridge", url="http://new", port=2))
        r = await repo.get("a")
        assert r.type == "bridge"
        assert r.url == "http://new"
        assert r.port == 2

    @pytest.mark.asyncio
    async def test_get_nonexistent(self, repos):
        r = await repos["agent"].get("nobody")
        assert r is None

    @pytest.mark.asyncio
    async def test_list_all(self, repos):
        repo = repos["agent"]
        await repo.upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1))
        await repo.upsert(AgentRecord(name="b", type="bridge", url="http://b", port=2))
        result = await repo.list()
        assert len(result) == 2
        names = {r.name for r in result}
        assert names == {"a", "b"}

    @pytest.mark.asyncio
    async def test_list_by_status(self, repos):
        repo = repos["agent"]
        await repo.upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1, status="connected"))
        await repo.upsert(AgentRecord(name="b", type="bridge", url="http://b", port=2, status="error"))
        connected = await repo.list(status="connected")
        assert len(connected) == 1
        assert connected[0].name == "a"

    @pytest.mark.asyncio
    async def test_update_status(self, repos):
        repo = repos["agent"]
        await repo.upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1))
        await repo.update_status("a", "error", "connection refused")
        r = await repo.get("a")
        assert r.status == "error"
        assert r.error_message == "connection refused"

    @pytest.mark.asyncio
    async def test_delete(self, repos):
        repo = repos["agent"]
        await repo.upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1))
        await repo.delete("a")
        r = await repo.get("a")
        assert r is None


# ── TaskRepo ──────────────────────────────────────────────────────────────


class TestTaskRepo:
    @pytest.mark.asyncio
    async def test_create_and_get(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="agent-a"))
        t = await repo.get("t1")
        assert t is not None
        assert t.local_task_id == "t1"
        assert t.agent_name == "agent-a"
        assert t.state == "PENDING"
        assert t.created_at is not None

    @pytest.mark.asyncio
    async def test_create_with_server_task_id(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="a", server_task_id="srv-123"))
        t = await repo.get("t1")
        assert t.server_task_id == "srv-123"

    @pytest.mark.asyncio
    async def test_update(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="a"))
        await repo.update("t1", state="COMPLETED", server_task_id="srv-1")
        t = await repo.get("t1")
        assert t.state == "COMPLETED"
        assert t.server_task_id == "srv-1"
        assert t.updated_at is not None

    @pytest.mark.asyncio
    async def test_update_no_fields(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="a"))
        await repo.update("t1")  # no fields — should not raise
        t = await repo.get("t1")
        assert t.state == "PENDING"

    @pytest.mark.asyncio
    async def test_list_ordered_by_created_desc(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="a"))
        await repo.create(TaskRecord(local_task_id="t2", agent_name="b"))
        result, total = await repo.list()
        assert len(result) == 2
        assert total == 2
        assert result[0].local_task_id == "t2"  # newest first

    @pytest.mark.asyncio
    async def test_list_filter_by_agent(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="a"))
        await repo.create(TaskRecord(local_task_id="t2", agent_name="b"))
        result, total = await repo.list(agent_name="a")
        assert len(result) == 1
        assert total == 1
        assert result[0].agent_name == "a"

    @pytest.mark.asyncio
    async def test_list_filter_by_state(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="a"))
        await repo.create(TaskRecord(local_task_id="t2", agent_name="a"))
        await repo.update("t2", state="COMPLETED")
        result, total = await repo.list(state="COMPLETED")
        assert len(result) == 1
        assert total == 1
        assert result[0].local_task_id == "t2"

    @pytest.mark.asyncio
    async def test_get_by_context(self, repos):
        repo = repos["task"]
        await repo.create(TaskRecord(local_task_id="t1", agent_name="a", context_id="ctx-1"))
        await repo.update("t1", server_task_id="srv-1")
        await repo.create(TaskRecord(local_task_id="t2", agent_name="a", context_id="ctx-1"))
        await repo.update("t2", server_task_id="srv-2")
        t = await repo.get_by_context("ctx-1")
        assert t is not None
        assert t.local_task_id == "t2"  # most recently updated

    @pytest.mark.asyncio
    async def test_get_nonexistent(self, repos):
        t = await repos["task"].get("nope")
        assert t is None


# ── MessageRepo ───────────────────────────────────────────────────────────


class TestMessageRepo:
    @pytest.mark.asyncio
    async def test_append_and_get(self, repos):
        repo = repos["message"]
        await repo.append(MessageRecord(task_id="t1", role="user", content="hello"))
        await repo.append(MessageRecord(task_id="t1", role="agent", content="hi there"))
        msgs = await repo.get_by_task("t1")
        assert len(msgs) == 2
        assert msgs[0].role == "user"
        assert msgs[1].content == "hi there"

    @pytest.mark.asyncio
    async def test_append_auto_timestamp(self, repos):
        repo = repos["message"]
        await repo.append(MessageRecord(task_id="t1", role="user", content="hi"))
        msgs = await repo.get_by_task("t1")
        assert msgs[0].timestamp is not None

    @pytest.mark.asyncio
    async def test_get_empty(self, repos):
        msgs = await repos["message"].get_by_task("nope")
        assert msgs == []

    @pytest.mark.asyncio
    async def test_explicit_timestamp(self, repos):
        repo = repos["message"]
        await repo.append(MessageRecord(task_id="t1", role="user", content="hi", timestamp="2026-01-01T00:00:00"))
        msgs = await repo.get_by_task("t1")
        assert msgs[0].timestamp == "2026-01-01T00:00:00"

    @pytest.mark.asyncio
    async def test_get_by_context(self, repos):
        from host.data.models import TaskRecord

        task_repo = repos["task"]
        msg_repo = repos["message"]

        # Create tasks with context
        await task_repo.create(TaskRecord(local_task_id="t1", agent_name="agent-a", context_id="ctx-1"))
        await task_repo.create(TaskRecord(local_task_id="t2", agent_name="agent-a", context_id="ctx-1"))
        await task_repo.create(TaskRecord(local_task_id="t3", agent_name="agent-b", context_id="ctx-2"))

        # Append messages to tasks
        await msg_repo.append(MessageRecord(task_id="t1", role="user", content="hello"))
        await msg_repo.append(MessageRecord(task_id="t2", role="agent", content="hi there"))
        await msg_repo.append(MessageRecord(task_id="t3", role="user", content="other context"))

        msgs = await msg_repo.get_by_context("ctx-1")
        assert len(msgs) == 2
        assert msgs[0].task_id == "t1"
        assert msgs[0].content == "hello"
        assert msgs[1].task_id == "t2"
        assert msgs[1].content == "hi there"

    @pytest.mark.asyncio
    async def test_get_by_context_empty(self, repos):
        msgs = await repos["message"].get_by_context("nonexistent")
        assert msgs == []


# ── TraceRepo ─────────────────────────────────────────────────────────────


class TestTraceRepo:
    @pytest.mark.asyncio
    async def test_append_and_get(self, repos):
        repo = repos["trace"]
        await repo.append(TraceEvent(task_id="t1", event_type="send", agent_name="a", data_json='{"text":"hi"}'))
        await repo.append(TraceEvent(task_id="t1", event_type="response", agent_name="a", data_json='{"full_text":"hello"}'))
        events = await repo.get_by_task("t1")
        assert len(events) == 2
        assert events[0].event_type == "send"
        assert events[1].event_type == "response"

    @pytest.mark.asyncio
    async def test_get_by_agent(self, repos):
        repo = repos["trace"]
        await repo.append(TraceEvent(task_id="t1", event_type="send", agent_name="a", data_json="{}"))
        await repo.append(TraceEvent(task_id="t2", event_type="send", agent_name="b", data_json="{}"))
        await repo.append(TraceEvent(task_id="t3", event_type="error", agent_name="a", data_json="{}"))
        events = await repo.get_by_agent("a", limit=2)
        assert len(events) == 2
        # ordered by timestamp DESC, so error comes first (t3), then t1
        assert events[0].task_id == "t3"

    @pytest.mark.asyncio
    async def test_get_errors(self, repos):
        repo = repos["trace"]
        await repo.append(TraceEvent(task_id="t1", event_type="send", agent_name="a", data_json="{}"))
        await repo.append(TraceEvent(task_id="t2", event_type="error", agent_name="a", data_json='{"message":"boom"}'))
        errors = await repo.get_errors("2020-01-01")
        assert len(errors) == 1
        assert errors[0].event_type == "error"

    @pytest.mark.asyncio
    async def test_get_by_context(self, repos):
        repo = repos["trace"]
        await repo.append(TraceEvent(task_id="t1", context_id="ctx-1", event_type="send", agent_name="a", data_json="{}"))
        await repo.append(TraceEvent(task_id="t2", context_id="ctx-1", event_type="response", agent_name="b", data_json="{}"))
        await repo.append(TraceEvent(task_id="t3", context_id="ctx-2", event_type="send", agent_name="a", data_json="{}"))
        events = await repo.get_by_context("ctx-1")
        assert len(events) == 2
        assert all(e.context_id == "ctx-1" for e in events)

    @pytest.mark.asyncio
    async def test_get_by_context_empty(self, repos):
        events = await repos["trace"].get_by_context("nonexistent")
        assert events == []

    @pytest.mark.asyncio
    async def test_get_by_context_ignores_null(self, repos):
        repo = repos["trace"]
        await repo.append(TraceEvent(task_id="t1", context_id=None, event_type="send", agent_name="a", data_json="{}"))
        await repo.append(TraceEvent(task_id="t2", context_id="ctx-1", event_type="response", agent_name="b", data_json="{}"))
        events = await repo.get_by_context("ctx-1")
        assert len(events) == 1
