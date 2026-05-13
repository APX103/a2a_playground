"""Fixtures, SSE/JSON-RPC helpers, and LLM gate for real-agent e2e tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
import yaml

from a2a.types import AgentCard, AgentCapabilities, AgentInterface
from openai import AsyncOpenAI

from agents.helloworld.__main__ import build_agent_card, create_app
from e2e.conftest import E2EHostInfo, _get_random_port, _start_server
from host.api.app import create_app as create_host_app
from host.core.messaging import MessageBus
from host.core.registry import AgentConnection, Registry
from host.core.tracing import Tracer
from host.data.database import Database
from host.data.models import AgentRecord
from host.data.repository import AgentRepo, MessageRepo, TaskRepo, TraceRepo

pytestmark = pytest.mark.asyncio

_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config.yaml"


# ---------------------------------------------------------------------------
# pytest marker registration
# ---------------------------------------------------------------------------

def pytest_configure(config):
    config.addinivalue_line("markers", "real_llm: test requires a live LLM API")


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def _load_helloworld_instances() -> list[dict[str, Any]]:
    """Read config.yaml and return instances filtered to type=="helloworld"."""
    with open(_CONFIG_PATH) as f:
        raw = yaml.safe_load(f) or {}
    return [i for i in raw.get("instances", []) if i.get("type") == "helloworld"]


def _get_llm_config() -> dict[str, Any]:
    """Return the global LLM config dict from config.yaml."""
    with open(_CONFIG_PATH) as f:
        raw = yaml.safe_load(f) or {}
    return raw.get("llm", {})


# ---------------------------------------------------------------------------
# SSE helper
# ---------------------------------------------------------------------------

async def send_sse_message(
    base_url: str,
    agent_name: str,
    message: str,
    context_id: str | None = None,
    timeout: float = 60.0,
) -> list[dict]:
    """Send an A2A sendStreamingMessage via Host proxy and parse SSE events.

    Uses PascalCase "SendStreamingMessage" method name for compatibility with
    agents that expect the Go/Python A2A SDK casing.

    Returns a list of parsed JSON objects (one per SSE ``data:`` line).
    """
    params: dict[str, Any] = {
        "message": {
            "message_id": str(uuid4()),
            "role": "ROLE_USER",
            "parts": [{"text": message}],
        },
    }
    if context_id is not None:
        params["message"]["context_id"] = context_id

    payload = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "SendStreamingMessage",
        "params": params,
    }

    events: list[dict] = []
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
        async with client.stream(
            "POST",
            f"/agent/{agent_name}",
            json=payload,
            headers={"Accept": "text/event-stream"},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:]  # strip "data:" prefix
                if not data_str:
                    continue
                try:
                    rpc = json.loads(data_str)
                    result = rpc.get("result", {})
                    if result:
                        events.append(result)
                except json.JSONDecodeError:
                    pass
    return events


# ---------------------------------------------------------------------------
# JSON-RPC helper
# ---------------------------------------------------------------------------

async def send_jsonrpc(
    base_url: str,
    method: str,
    params: dict[str, Any],
    timeout: float = 60.0,
) -> dict:
    """Send a non-streaming A2A JSON-RPC request and return the parsed response."""
    payload = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": method,
        "params": params,
    }
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
        resp = await client.post(
            "/api/jsonrpc",
            json=payload,
        )
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# Event extractors
# ---------------------------------------------------------------------------

def extract_artifact_text(events: list[dict]) -> str:
    """Extract concatenated text from artifact parts across all events."""
    texts: list[str] = []
    for ev in events:
        artifact = ev.get("artifactUpdate", {}).get("artifact") or ev.get("artifact")
        if not artifact:
            continue
        for part in artifact.get("parts", []):
            text = part.get("text", "")
            if text:
                texts.append(text)
    return "".join(texts)


def extract_status_texts(events: list[dict]) -> list[str]:
    """Extract task status values from all events."""
    statuses: list[str] = []
    for ev in events:
        status_update = ev.get("statusUpdate")
        if not status_update:
            continue
        state = status_update.get("status", {}).get("state", "")
        if state:
            statuses.append(state)
    return statuses


def extract_task_id(events: list[dict]) -> str | None:
    """Extract the task ID from the first event that has one."""
    for ev in events:
        tid = ev.get("taskId") or ev.get("task", {}).get("id")
        if tid:
            return str(tid)
    return None


# ---------------------------------------------------------------------------
# LLM gate fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture(scope="session")
async def llm_available():
    """Verify LLM API is reachable; skip session if not."""
    llm_cfg = _get_llm_config()
    client = AsyncOpenAI(
        api_key=llm_cfg.get("api_key", ""),
        base_url=llm_cfg.get("api_base", "https://api.openai.com/v1"),
    )
    try:
        await client.chat.completions.create(
            model=llm_cfg.get("model", "gpt-4o"),
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=1,
        )
    except Exception as exc:
        pytest.skip(f"LLM API unavailable: {exc}")
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# Real Host fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def real_host(llm_available) -> E2EHostInfo:
    """Spin up a full Host stack (DB, Registry, MessageBus, Tracer) on a random port."""
    db = Database(":memory:")
    await db.connect()

    agent_repo = AgentRepo(db)
    task_repo = TaskRepo(db)
    message_repo = MessageRepo(db)
    trace_repo = TraceRepo(db)

    tracer = Tracer(trace_repo)
    registry = Registry(agent_repo)
    message_bus = MessageBus(registry, tracer, message_repo, task_repo)

    app = create_host_app(registry, task_repo, tracer)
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


# ---------------------------------------------------------------------------
# Real helloworld agents fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def helloworld_agents(real_host: E2EHostInfo):
    """Start 2 real helloworld agents and register both in the Host.

    Yields ``(host_info, agent_a_url, agent_b_url)``.
    """
    from host.config import InstanceConfig

    instances = _load_helloworld_instances()
    if len(instances) < 2:
        pytest.skip("Need at least 2 helloworld instances in config.yaml")

    llm_cfg = _get_llm_config()
    agent_names = ["agent-a", "agent-b"]
    agent_urls: list[str] = []
    servers: list = []

    for name in agent_names:
        # Build a minimal InstanceConfig for the agent
        instance_data = next(
            (i for i in instances if i.get("name") == name),
            {"name": name, "port": 0, "type": "helloworld"},
        )
        instance = InstanceConfig(instance_data, llm_cfg)

        # Create the Starlette app
        app = create_app(name, host_url=real_host.base_url)
        url, server = await _start_server(app)
        agent_urls.append(url)
        servers.append(server)

        # Build agent card and register in Host
        card = AgentCard(
            name=name,
            description=f"A helloworld agent ({name}) powered by OpenAI-format LLM",
            version="0.1.0",
            capabilities=AgentCapabilities(streaming=True, extended_agent_card=False),
            supported_interfaces=[
                AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0"),
            ],
        )
        conn = AgentConnection(card, url)
        real_host.registry._connections[name] = conn
        await real_host.registry._repo.upsert(AgentRecord(
            name=name,
            type="helloworld",
            url=url,
            port=0,
            skills_json=json.dumps(instance.skills),
            status="connected",
        ))

    yield real_host, agent_urls[0], agent_urls[1]

    for server in servers:
        server.should_exit = True
