"""Tests for API layer: discovery routes, proxy."""

import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from starlette.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Mount, Route


# ── Discovery routes ───────────────────────────────────────────────────────


class TestDiscoveryRoutes:
    def _make_app(self, repos, message_repo=None):
        from host.core.tracing import Tracer
        from host.core.registry import Registry
        from host.api.discovery import create_discovery_routes

        registry = Registry(repos["agent"])
        tracer = Tracer(repos["trace"])

        routes = create_discovery_routes(registry, repos["task"], tracer, message_repo=message_repo)
        starlette_routes = [Route(path, endpoint, methods=methods) for path, endpoint, methods in routes]
        return Starlette(routes=starlette_routes)

    @pytest.mark.asyncio
    async def test_list_agents_empty(self, repos):
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/agents")
            assert resp.status_code == 200
            assert resp.json() == []

    @pytest.mark.asyncio
    async def test_list_agents_with_data(self, repos):
        from host.data.models import AgentRecord

        await repos["agent"].upsert(AgentRecord(
            name="test-agent", type="helloworld",
            url="http://localhost:10001", port=10001,
        ))
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/agents")
            data = resp.json()
            assert len(data) == 1
            assert data[0]["name"] == "test-agent"
            assert data[0]["status"] == "disconnected"
            assert data[0]["url"] == "/agent/test-agent"

    @pytest.mark.asyncio
    async def test_get_agent_found(self, repos):
        from host.data.models import AgentRecord

        await repos["agent"].upsert(AgentRecord(
            name="test-agent", type="helloworld",
            url="http://localhost:10001", port=10001,
        ))
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/agents/test-agent")
            assert resp.status_code == 200
            data = resp.json()
            assert data["name"] == "test-agent"

    @pytest.mark.asyncio
    async def test_get_agent_not_found(self, repos):
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/agents/nonexistent")
            assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_capabilities_response(self, repos):
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/capabilities")
            assert resp.status_code == 200
            data = resp.json()
            assert data["name"] == "a2a-playground-host"
            assert data["protocol_version"] == "a2a-1.0"
            assert "endpoints" in data
            assert "message_format" in data
            assert "tool_definitions" in data
            # Verify tool definitions match HOST_TOOLS
            tool_names = {t["function"]["name"] for t in data["tool_definitions"]}
            assert "list_agents" in tool_names
            assert "send_to_agent" in tool_names
            assert "get_agent_info" in tool_names

    @pytest.mark.asyncio
    async def test_list_tasks_empty(self, repos):
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/tasks")
            assert resp.status_code == 200
            data = resp.json()
            assert data["items"] == []
            assert data["total"] == 0

    @pytest.mark.asyncio
    async def test_list_tasks_with_data(self, repos):
        from host.data.models import TaskRecord

        await repos["task"].create(TaskRecord(local_task_id="t1", agent_name="agent-a", server_task_id="srv-123"))
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/tasks")
            data = resp.json()
            assert len(data["items"]) == 1
            assert data["items"][0]["local_task_id"] == "t1"
            assert data["items"][0]["display_id"] == "srv-123"[:12]

    @pytest.mark.asyncio
    async def test_list_tasks_filter_by_agent(self, repos):
        from host.data.models import TaskRecord

        await repos["task"].create(TaskRecord(local_task_id="t1", agent_name="a"))
        await repos["task"].create(TaskRecord(local_task_id="t2", agent_name="b"))
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/tasks?agent_name=a")
            data = resp.json()
            assert len(data["items"]) == 1
            assert data["items"][0]["agent_name"] == "a"

    @pytest.mark.asyncio
    async def test_task_trace(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hello")
        await tracer.record_response("t1", "world")

        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/tasks/t1/trace")
            assert resp.status_code == 200
            data = resp.json()
            assert "SEND: hello" in data["trace"]
            assert "world" in data["trace"]

    @pytest.mark.asyncio
    async def test_task_trace_nonexistent(self, repos):
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/tasks/nonexistent/trace")
            assert resp.status_code == 200
            assert resp.json()["trace"] == "(no trace yet)"

    @pytest.mark.asyncio
    async def test_context_trace(self, repos):
        from host.core.tracing import Tracer

        tracer = Tracer(repos["trace"])
        await tracer.record_send("t1", "a", "b", "hello", context_id="ctx-1")
        await tracer.record_response("t1", "world", context_id="ctx-1")

        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/traces/ctx-1")
            assert resp.status_code == 200
            data = resp.json()
            assert data["context_id"] == "ctx-1"
            assert "SEND: hello" in data["trace"]
            assert "world" in data["trace"]

    @pytest.mark.asyncio
    async def test_context_trace_nonexistent(self, repos):
        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/traces/nonexistent")
            assert resp.status_code == 200
            assert resp.json()["trace"] == "(no trace yet)"

    @pytest.mark.asyncio
    async def test_list_contexts(self, repos):
        from host.data.models import TaskRecord

        await repos["task"].create(TaskRecord(local_task_id="t1", agent_name="agent-a", context_id="ctx-1"))
        await repos["task"].create(TaskRecord(local_task_id="t2", agent_name="agent-a", context_id="ctx-1"))
        await repos["task"].create(TaskRecord(local_task_id="t3", agent_name="agent-b", context_id="ctx-2"))
        # Update states so they show up
        await repos["task"].update("t1", state="COMPLETED")
        await repos["task"].update("t2", state="RESPONDED")
        await repos["task"].update("t3", state="COMPLETED")

        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/contexts")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 2
            ctx_ids = {c["context_id"] for c in data}
            assert ctx_ids == {"ctx-1", "ctx-2"}

    @pytest.mark.asyncio
    async def test_list_contexts_filter_by_agent(self, repos):
        from host.data.models import TaskRecord

        await repos["task"].create(TaskRecord(local_task_id="t1", agent_name="agent-a", context_id="ctx-1"))
        await repos["task"].update("t1", state="COMPLETED")

        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/contexts?agent_name=agent-a")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["context_id"] == "ctx-1"
            assert data[0]["agent_name"] == "agent-a"

    @pytest.mark.asyncio
    async def test_list_contexts_legacy_agent_name(self, repos):
        """Legacy format 'user->agent' should be parsed to just 'agent'."""
        from host.data.models import TaskRecord

        await repos["task"].create(TaskRecord(local_task_id="t1", agent_name="user->agent-a", context_id="ctx-1"))
        await repos["task"].update("t1", state="COMPLETED")

        app = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.get("/api/contexts")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 1
            assert data[0]["agent_name"] == "agent-a"

    @pytest.mark.asyncio
    async def test_get_context_messages(self, repos):
        from host.data.models import TaskRecord, MessageRecord

        await repos["task"].create(TaskRecord(local_task_id="t1", agent_name="agent-a", context_id="ctx-1"))
        await repos["message"].append(MessageRecord(task_id="t1", role="user", content="hello"))
        await repos["message"].append(MessageRecord(task_id="t1", role="agent", content="hi there"))

        app = self._make_app(repos, message_repo=repos["message"])
        with TestClient(app) as client:
            resp = client.get("/api/contexts/ctx-1/messages")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) == 2
            assert data[0]["role"] == "user"
            assert data[0]["content"] == "hello"
            assert data[1]["role"] == "agent"
            assert data[1]["content"] == "hi there"

    @pytest.mark.asyncio
    async def test_get_context_messages_no_repo(self, repos):
        app = self._make_app(repos, message_repo=None)
        with TestClient(app) as client:
            resp = client.get("/api/contexts/ctx-1/messages")
            assert resp.status_code == 500
            assert "message repo not available" in resp.json()["error"]


# ── Proxy routes ─────────────────────────────────────────────────────────


class TestProxyRoutes:
    def _make_app(self, repos):
        from host.core.registry import Registry
        from host.api.proxy import create_proxy_routes

        registry = Registry(repos["agent"])

        starlette_routes = [
            Route("/agent" + path, endpoint, methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
            for path, endpoint in create_proxy_routes(registry)
        ]
        return Starlette(routes=starlette_routes), registry

    @pytest.mark.asyncio
    async def test_proxy_agent_not_found(self, repos):
        app, _ = self._make_app(repos)
        with TestClient(app) as client:
            resp = client.post("/agent/nonexistent", json={"test": True})
            assert resp.status_code == 404
            data = resp.json()
            assert "not found" in data["error"].lower()


# ── App factory ──────────────────────────────────────────────────────────


class TestAppFactory:
    @pytest.mark.asyncio
    async def test_create_app_mounts_routes(self, repos):
        from host.core.tracing import Tracer
        from host.core.registry import Registry
        from host.api.app import create_app

        registry = Registry(repos["agent"])
        tracer = Tracer(repos["trace"])

        app = create_app(registry, repos["task"], tracer)
        assert app is not None

        with TestClient(app) as client:
            # Discovery route should be accessible
            resp = client.get("/api/agents")
            assert resp.status_code == 200
            # Proxy route should return 404 for unknown agent
            resp = client.post("/agent/nonexistent", json={})
            assert resp.status_code == 404
