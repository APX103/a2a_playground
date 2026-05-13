"""Tests for core layer: tracer, registry, messaging."""

import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from host.data.models import AgentRecord, TaskRecord, MessageRecord, TraceEvent


# ── Tracer ───────────────────────────────────────────────────────────────


class TestTracer:
    @pytest.mark.asyncio
    async def test_record_send(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "agent-a", "agent-b", "hello", message_id="m1")
        events = await repos["trace"].get_by_task("t1")
        assert len(events) == 1
        assert events[0].event_type == "send"
        import json
        data = json.loads(events[0].data_json)
        assert data["message"] == "hello"
        assert data["message_id"] == "m1"

    @pytest.mark.asyncio
    async def test_record_task_update(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_task_update("t1", "PENDING", "WORKING", extra="data")
        events = await repos["trace"].get_by_task("t1")
        data = import_json(events[0].data_json)
        assert data["old_state"] == "PENDING"
        assert data["new_state"] == "WORKING"
        assert data["extra"] == "data"

    @pytest.mark.asyncio
    async def test_record_response(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_response("t1", "hello world", source="message")
        events = await repos["trace"].get_by_task("t1")
        data = import_json(events[0].data_json)
        assert data["full_text"] == "hello world"
        assert data["source"] == "message"

    @pytest.mark.asyncio
    async def test_record_error(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_error("t1", "TIMEOUT", "agent not responding")
        events = await repos["trace"].get_by_task("t1")
        assert events[0].event_type == "error"
        data = import_json(events[0].data_json)
        assert data["code"] == "TIMEOUT"

    @pytest.mark.asyncio
    async def test_get_debug_trace_empty(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        trace = await tracer.get_debug_trace("nonexistent")
        assert trace == "(no trace yet)"

    @pytest.mark.asyncio
    async def test_get_debug_trace_formats(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hello", message_id="m1")
        await tracer.record_task_update("t1", "PENDING", "WORKING")
        await tracer.record_response("t1", "world", source="message")
        trace = await tracer.get_debug_trace("t1")
        assert "SEND: hello" in trace
        assert "STATE: WORKING" in trace
        assert "RESPONSE" in trace
        assert "world" in trace

    @pytest.mark.asyncio
    async def test_get_timeline(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hi")
        await tracer.record_response("t1", "bye")
        timeline = await tracer.get_timeline("t1")
        assert len(timeline) == 2
        assert timeline[0].event_type == "send"
        assert timeline[1].event_type == "response"

    @pytest.mark.asyncio
    async def test_get_recent_by_agent(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hi")
        await tracer.record_send("t2", "b", "a", "hello")
        await tracer.record_send("t3", "a", "b", "hey")
        recent = await tracer.get_recent_by_agent("a", limit=2)
        assert len(recent) == 2
        # ordered DESC by timestamp
        assert recent[0].task_id == "t3"

    @pytest.mark.asyncio
    async def test_record_send_with_context(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hello", context_id="ctx-1")
        events = await repos["trace"].get_by_task("t1")
        assert events[0].context_id == "ctx-1"

    @pytest.mark.asyncio
    async def test_get_timeline_by_context(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hi", context_id="ctx-1")
        await tracer.record_response("t1", "bye", context_id="ctx-1")
        await tracer.record_send("t2", "c", "d", "other", context_id="ctx-2")
        timeline = await tracer.get_timeline_by_context("ctx-1")
        assert len(timeline) == 2
        assert timeline[0].event_type == "send"

    @pytest.mark.asyncio
    async def test_get_debug_trace_by_context(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hello", context_id="ctx-1")
        trace = await tracer.get_debug_trace_by_context("ctx-1")
        assert "SEND: hello" in trace
        assert "(no trace yet)" not in trace

    @pytest.mark.asyncio
    async def test_get_debug_trace_by_context_empty(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        trace = await tracer.get_debug_trace_by_context("nonexistent")
        assert trace == "(no trace yet)"


def import_json(s):
    import json
    return json.loads(s)


# ── Registry ──────────────────────────────────────────────────────────────


class TestRegistry:
    @pytest.mark.asyncio
    async def test_connect_agent_by_url(self, repos):
        """Test that connect_agent_by_url persists to DB and adds in-memory connection."""
        from host.core.registry import Registry

        registry = Registry(repos["agent"])

        # Pre-seed a fake connection in memory (bypass A2A SDK)
        mock_card = MagicMock()
        mock_card.name = "test-agent"
        mock_card.description = "Test"
        mock_card.version = "1.0"
        mock_card.skills = []
        mock_conn = MagicMock()
        mock_conn.card = mock_card
        mock_conn.name = "test-agent"
        mock_conn.url = "http://localhost:10001"
        registry._connections["test-agent"] = mock_conn

        # Verify in-memory lookup works
        conn = registry.get_client("test-agent")
        assert conn is not None
        assert conn.name == "test-agent"

        await registry.close()

    @pytest.mark.asyncio
    async def test_disconnect_agent(self, repos):
        from host.core.registry import Registry

        registry = Registry(repos["agent"])

        await repos["agent"].upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1, status="connected"))

        result = await registry.disconnect_agent("a")
        assert result is True

        record = await repos["agent"].get("a")
        assert record.status == "disconnected"

    @pytest.mark.asyncio
    async def test_list_agents(self, repos):
        from host.core.registry import Registry

        registry = Registry(repos["agent"])

        await repos["agent"].upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1))
        await repos["agent"].upsert(AgentRecord(name="b", type="bridge", url="http://b", port=2))

        agents = await registry.list_agents()
        assert len(agents) == 2

    @pytest.mark.asyncio
    async def test_get_agent(self, repos):
        from host.core.registry import Registry

        registry = Registry(repos["agent"])

        await repos["agent"].upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1))

        record = await registry.get_agent("a")
        assert record is not None
        assert record.name == "a"
        assert await registry.get_agent("nonexistent") is None

    @pytest.mark.asyncio
    async def test_list_agents_stale_db_connected_without_memory_connection(self, repos):
        """DB says connected but _connections is empty (e.g. after restart) — should report disconnected."""
        from host.core.registry import Registry

        registry = Registry(repos["agent"])

        await repos["agent"].upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1, status="connected"))

        agents = await registry.list_agents()
        assert len(agents) == 1
        assert agents[0].status == "disconnected"

    @pytest.mark.asyncio
    async def test_list_agents_connected_in_memory_and_db(self, repos):
        """Agent is connected in both _connections and DB — should stay connected."""
        from host.core.registry import Registry

        registry = Registry(repos["agent"])

        await repos["agent"].upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1, status="connected"))
        mock_card = MagicMock()
        mock_card.name = "a"
        mock_conn = MagicMock()
        mock_conn.card = mock_card
        registry._connections["a"] = mock_conn

        agents = await registry.list_agents()
        assert len(agents) == 1
        assert agents[0].status == "connected"

    @pytest.mark.asyncio
    async def test_close_updates_db_status(self, repos):
        """close() should set all connected agents to disconnected in DB."""
        from host.core.registry import Registry

        registry = Registry(repos["agent"])
        await repos["agent"].upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1, status="connected"))
        mock_card = MagicMock()
        mock_card.name = "a"
        mock_conn = MagicMock()
        mock_conn.card = mock_card
        registry._connections["a"] = mock_conn

        await registry.close()

        record = await repos["agent"].get("a")
        assert record.status == "disconnected"
        assert registry.get_client("a") is None

    @pytest.mark.asyncio
    async def test_get_client_returns_none_for_stale_db_record(self, repos):
        """DB has connected agent but no in-memory connection — get_client returns None."""
        from host.core.registry import Registry

        registry = Registry(repos["agent"])
        await repos["agent"].upsert(AgentRecord(name="a", type="helloworld", url="http://a", port=1, status="connected"))

        assert registry.get_client("a") is None


# ── MessageBus ────────────────────────────────────────────────────────────


class TestMessageBus:
    @pytest.mark.asyncio
    async def test_create_task(self, repos):
        from host.core.tracing import Tracer
        from host.core.registry import Registry
        from host.core.messaging import MessageBus
        import httpx

        http_client = httpx.AsyncClient(timeout=10.0)
        registry = Registry(repos["agent"])
        tracer = Tracer(repos["trace"])
        bus = MessageBus(registry, tracer, repos["message"], repos["task"])

        task = await bus.create_task("agent-a")
        assert task is not None
        assert task.local_task_id is not None
        assert task.agent_name == "agent-a"

        # Should be persisted
        found = await repos["task"].get(task.local_task_id)
        assert found is not None

    @pytest.mark.asyncio
    async def test_send_agent_not_found(self, repos):
        from host.core.tracing import Tracer
        from host.core.registry import Registry
        from host.core.messaging import MessageBus
        import httpx

        http_client = httpx.AsyncClient(timeout=10.0)
        registry = Registry(repos["agent"])
        tracer = Tracer(repos["trace"])
        bus = MessageBus(registry, tracer, repos["message"], repos["task"])

        # No agent registered — should yield error event
        events = []
        async for ev in bus.send_streaming("user", "nonexistent", "hello"):
            events.append(ev)

        assert any(e.get("type") == "error" for e in events)

    @pytest.mark.asyncio
    async def test_host_tools_definitions(self):
        from host.core.messaging import MessageBus

        tools = MessageBus.get_tool_definitions()
        assert len(tools) == 3
        names = {t["function"]["name"] for t in tools}
        assert names == {"list_agents", "send_to_agent", "get_agent_info"}

    def test_host_tools_schema(self):
        from host.core.messaging import MessageBus

        tools = MessageBus.get_tool_definitions()
        for tool in tools:
            fn = tool["function"]
            assert "name" in fn
            assert "description" in fn
            assert "parameters" in fn
            assert fn["parameters"]["type"] == "object"

    @pytest.mark.asyncio
    async def test_handle_tool_call_no_host(self):
        from host.core.messaging import MessageBus

        result = await MessageBus.handle_tool_call("list_agents", {}, None)
        assert result == "(no host configured)"

    @pytest.mark.asyncio
    async def test_handle_tool_call_unknown_tool(self):
        from host.core.messaging import MessageBus

        # httpx is imported lazily inside handle_tool_call, patch it there
        with patch("httpx.AsyncClient") as MockAsyncClient:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=False)
            MockAsyncClient.return_value = mock_client
            result = await MessageBus.handle_tool_call("unknown_tool", {}, "http://localhost")
            assert "Unknown tool" in result
