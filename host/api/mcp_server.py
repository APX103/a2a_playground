"""MCP compatibility layer — thin wrapper over core layer."""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from host.core.messaging import MessageBus
from host.core.registry import Registry


def create_mcp_server(registry: Registry, message_bus: MessageBus) -> FastMCP:
    mcp = FastMCP("a2a-tools", instructions="Tools for discovering and communicating with A2A agents.")

    @mcp.tool()
    async def list_agents() -> list[dict]:
        """List all connected A2A agents with their info."""
        agents = await registry.list_agents()
        result = []
        for r in agents:
            conn = registry.get_client(r.name)
            result.append({
                "name": r.name,
                "description": conn.card.description if conn else "",
                "url": f"/agent/{r.name}",
                "status": r.status,
                "skills": json.loads(r.skills_json) if r.skills_json else [],
            })
        return result

    @mcp.tool()
    async def send_to_agent(agent_name: str, message: str) -> str:
        """Send a message to a specific A2A agent and return its response."""
        return await message_bus.send("mcp_client", agent_name, message)

    @mcp.tool()
    async def get_agent_info(agent_name: str) -> dict:
        """Get detailed info about a specific A2A agent, including skills."""
        record = await registry.get_agent(agent_name)
        if record is None:
            return {"error": f"Agent '{agent_name}' not found"}
        conn = registry.get_client(agent_name)
        return {
            "name": record.name,
            "description": conn.card.description if conn else "",
            "url": f"/agent/{agent_name}",
            "status": record.status,
            "type": record.type,
            "skills": json.loads(record.skills_json) if record.skills_json else [],
        }

    @mcp.resource("a2a://agents")
    def agent_list_resource() -> str:
        """List all connected agents as a resource."""
        lines = []
        for name, conn in registry._connections.items():
            lines.append(f"- {conn.name}: {conn.card.description} (/agent/{conn.name})")
            for s in (conn.card.skills or []):
                lines.append(f"    * {s.id}: {s.description}")
        return "\n".join(lines) if lines else "(no agents connected)"

    return mcp
