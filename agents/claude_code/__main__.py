from __future__ import annotations

import argparse
import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from starlette.applications import Starlette
import uvicorn

from agents.claude_code.agent_executor import ClaudeCodeAgentExecutor
from agents.common.registration import register_with_host
from host.config import load_instance_config


def _build_skills(instance) -> list[AgentSkill]:
    if not instance.skills:
        return []
    result: list[AgentSkill] = []
    for s in instance.skills:
        result.append(
            AgentSkill(
                id=s.get("id", "skill"),
                name=s.get("name", "Skill"),
                description=s.get("description", ""),
                tags=s.get("tags", []),
                examples=s.get("examples", []),
            )
        )
    return result


def build_agent_card(instance) -> AgentCard:
    cc = instance.claude_code
    model_label = cc.model if cc.model else "claude"
    return AgentCard(
        name=instance.name,
        description=f"Claude Code agent ({instance.name}) — model: {model_label}",
        version="0.1.0",
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True, extended_agent_card=False),
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", url=f"http://127.0.0.1:{instance.port}", protocol_version="1.0")],
        skills=_build_skills(instance),
    )


async def _delayed_register(host_url: str, instance) -> None:
    await asyncio.sleep(1.5)
    await register_with_host(
        host_url=host_url,
        name=instance.name,
        agent_type=instance.type,
        port=instance.port,
        skills=instance.skills,
        url=instance.url or "",
        secret=instance.secret,
    )


def create_app(config_path: str | None = None, host_url: str | None = None) -> Starlette:
    if not config_path:
        config_path = os.environ.get("A2A_CONFIG_PATH")
    if not config_path:
        raise ValueError("config_path required: pass as argument or set A2A_CONFIG_PATH env var")
    instance = load_instance_config(config_path)
    if host_url is None:
        host_url = instance.host_url or os.environ.get("A2A_HOST_URL")

    agent_card = build_agent_card(instance)
    executor = ClaudeCodeAgentExecutor(instance.name, instance, host_url=host_url)
    request_handler = DefaultRequestHandler(
        agent_executor=executor,
        task_store=InMemoryTaskStore(),
        agent_card=agent_card,
    )
    routes = []
    routes.extend(create_agent_card_routes(agent_card))
    routes.extend(create_jsonrpc_routes(request_handler, "/", enable_v0_3_compat=False))

    @asynccontextmanager
    async def lifespan(app):
        if host_url:
            asyncio.create_task(_delayed_register(host_url, instance))
        yield

    return Starlette(routes=routes, lifespan=lifespan)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start a Claude Code A2A adapter agent")
    parser.add_argument("--config", type=str, required=True, help="Path to agent instance YAML config")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host")
    parser.add_argument("--host-url", type=str, default=None, help="Host discovery API URL")
    args = parser.parse_args()

    app = create_app(config_path=args.config, host_url=args.host_url)
    instance = load_instance_config(args.config)
    print(f"Starting {instance.name} on {args.host}:{instance.port}")
    uvicorn.run(app, host=args.host, port=instance.port)


if __name__ == "__main__":
    main()
