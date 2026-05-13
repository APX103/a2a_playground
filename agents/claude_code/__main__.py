from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from starlette.applications import Starlette
import uvicorn

from agents.claude_code.agent_executor import ClaudeCodeAgentExecutor
from host.config import InstanceConfig, load_config


def _build_skills(instance: InstanceConfig) -> list[AgentSkill]:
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


def build_agent_card(instance: InstanceConfig) -> AgentCard:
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


def create_app(instance_name: str | None = None, host_url: str | None = None) -> Starlette:
    if instance_name is None:
        instance_name = os.environ.get("A2A_INSTANCE_NAME")
    if host_url is None:
        host_url = os.environ.get("A2A_HOST_URL")
    if not instance_name:
        raise ValueError("instance_name required: pass as argument or set A2A_INSTANCE_NAME env var")
    config_path = Path(__file__).resolve().parent.parent.parent / "config.yaml"
    config = load_config(config_path)
    instance = next((i for i in config.instances if i.name == instance_name), None)
    if instance is None:
        available = [i.name for i in config.instances]
        raise ValueError(f"Unknown instance '{instance_name}'. Available: {available}")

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
    return Starlette(routes=routes)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start a Claude Code A2A adapter agent")
    parser.add_argument("--instance", type=str, required=True, help="Instance name from config.yaml")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host")
    parser.add_argument("--host-url", type=str, default=None, help="Host discovery API URL")
    args = parser.parse_args()

    app = create_app(args.instance, host_url=args.host_url)
    config_path = Path(__file__).resolve().parent.parent.parent / "config.yaml"
    config = load_config(config_path)
    instance = next((i for i in config.instances if i.name == args.instance), None)
    port = instance.port if instance else 8000
    print(f"Starting {args.instance} on {args.host}:{port}")
    uvicorn.run(app, host=args.host, port=port)


if __name__ == "__main__":
    main()
