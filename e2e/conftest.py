"""Shared e2e test fixtures and configuration."""

from __future__ import annotations

import asyncio
import socket
from dataclasses import dataclass

import pytest
import pytest_asyncio
import uvicorn

from a2a.types import AgentCard, AgentInterface

from e2e.fake_agent import FakeAgent, FakeAgentInfo
from host.api.app import create_app
from host.core.messaging import MessageBus
from host.core.registry import AgentConnection, Registry
from host.core.tracing import Tracer
from host.data.database import Database
from host.data.models import AgentRecord
from host.data.repository import AgentRepo, MessageRepo, TaskRepo, TraceRepo

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Server bootstrap helpers
# ---------------------------------------------------------------------------

async def _get_random_port() -> int:
    """Bind a socket to port 0, get the OS-assigned port, then close."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _start_server(app) -> tuple[str, uvicorn.Server]:
    """Start a Starlette/ASGI app on a random port. Returns (url, server)."""
    port = await _get_random_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    asyncio.create_task(server.serve())

    # Wait up to 2 s for the server to be ready.
    for _ in range(40):
        if server.started:
            break
        await asyncio.sleep(0.05)
    else:
        raise RuntimeError("Server did not start within 2 s")

    return f"http://127.0.0.1:{port}", server


# ---------------------------------------------------------------------------
# E2EHostInfo — wraps a running Host instance for test interaction
# ---------------------------------------------------------------------------

@dataclass
class E2EHostInfo:
    """Provides test-friendly access to a running Host instance."""

    base_url: str
    registry: Registry
    message_bus: MessageBus
    task_repo: TaskRepo
    message_repo: MessageRepo
    tracer: Tracer
    db: Database
    _server: uvicorn.Server

    async def register_fake_agent(
        self,
        name: str,
        url: str,
        description: str = "",
        version: str = "0.1.0",
        skills: list | None = None,
    ) -> None:
        """Register a fake agent directly into the Registry + DB."""
        card = AgentCard(
            name=name,
            description=description,
            version=version,
        )
        card.capabilities.streaming = True
        iface = AgentInterface(url=url, protocol_binding="JSONRPC")
        card.supported_interfaces.append(iface)
        conn = AgentConnection(card, url)
        self.registry._connections[name] = conn
        await self.registry._repo.upsert(AgentRecord(
            name=name,
            type="fake",
            url=url,
            port=0,
            skills_json="[]",
            status="connected",
        ))

    async def shutdown(self) -> None:
        """Gracefully shut down the Host server and database."""
        self._server.should_exit = True
        await self.db.close()
        # Reset the proxy's global httpx client to avoid stale event-loop refs.
        from host.api import proxy as _proxy_mod
        await _proxy_mod.close_client()


# ---------------------------------------------------------------------------
# start_custom_agent — helper used by fixtures (and later, parametric tests)
# ---------------------------------------------------------------------------

async def start_custom_agent(
    host: E2EHostInfo, agent: FakeAgent
) -> tuple[FakeAgentInfo, uvicorn.Server]:
    """Start a FakeAgent and register it with the Host."""
    url, server = await _start_server(agent.app)
    info = FakeAgentInfo(name=agent.name, url=url)
    agent.received_messages = info.received_messages  # share the list
    await host.register_fake_agent(name=agent.name, url=url)
    return info, server


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def e2e_host() -> E2EHostInfo:
    """Spin up a full Host (DB + all layers + HTTP server) on a random port."""
    db = Database(":memory:")
    await db.connect()

    agent_repo = AgentRepo(db)
    task_repo = TaskRepo(db)
    message_repo = MessageRepo(db)
    trace_repo = TraceRepo(db)

    tracer = Tracer(trace_repo)
    registry = Registry(agent_repo)
    message_bus = MessageBus(registry, tracer, message_repo, task_repo)

    app = create_app(registry, task_repo, tracer, message_bus=message_bus, message_repo=message_repo)
    url, server = await _start_server(app)

    info = E2EHostInfo(
        base_url=url,
        registry=registry,
        message_bus=message_bus,
        task_repo=task_repo,
        message_repo=message_repo,
        tracer=tracer,
        db=db,
        _server=server,
    )

    yield info
    await info.shutdown()


@pytest_asyncio.fixture
async def fake_agent(e2e_host: E2EHostInfo) -> FakeAgentInfo:
    """Start a single echo-mode FakeAgent and register it with the Host."""
    agent = FakeAgent(name="agent-a", mode="echo")
    url, server = await _start_server(agent.app)
    info = FakeAgentInfo(name=agent.name, url=url)
    agent.received_messages = info.received_messages  # share the list
    await e2e_host.register_fake_agent(name=agent.name, url=url)

    yield info

    server.should_exit = True


@pytest_asyncio.fixture
async def fake_agent_multi(e2e_host: E2EHostInfo) -> list[FakeAgentInfo]:
    """Start two echo-mode FakeAgents and register both with the Host."""
    agents: list[FakeAgent] = [
        FakeAgent(name="agent-a", mode="echo"),
        FakeAgent(name="agent-b", mode="echo"),
    ]
    infos: list[FakeAgentInfo] = []
    servers: list[uvicorn.Server] = []

    for agent in agents:
        url, server = await _start_server(agent.app)
        info = FakeAgentInfo(name=agent.name, url=url)
        agent.received_messages = info.received_messages
        await e2e_host.register_fake_agent(name=agent.name, url=url)
        infos.append(info)
        servers.append(server)

    yield infos

    for server in servers:
        server.should_exit = True
