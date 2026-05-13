"""Agent registration, discovery, and lifecycle management."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory

from host.config import AppConfig, InstanceConfig
from host.data.models import AgentRecord
from host.data.repository import AgentRepo


class AgentConnection:
    """Wraps a remote agent's A2A card and URL."""

    def __init__(self, card, url: str) -> None:
        self.card = card
        self.name = card.name
        self.url = url

    def create_client(self):
        """Create a fresh A2A client for the current event loop."""
        http_client = httpx.AsyncClient(timeout=120.0)
        config = ClientConfig(
            httpx_client=http_client,
            supported_protocol_bindings=["JSONRPC", "HTTP_JSON"],
        )
        return ClientFactory(config).create(self.card)

    def info_dict(self) -> dict:
        skills = []
        for s in (self.card.skills or []):
            skills.append({
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "tags": list(s.tags or []),
                "examples": list(s.examples or []),
            })
        return {
            "name": self.name,
            "description": self.card.description,
            "url": f"/agent/{self.name}",
            "version": self.card.version,
            "skills": skills,
        }


class Registry:
    """Manages agent connections with retry and DB persistence."""

    MAX_RETRIES = 3
    RETRY_DELAYS = [1.0, 2.0, 4.0]

    def __init__(self, agent_repo: AgentRepo) -> None:
        self._repo = agent_repo
        self._connections: dict[str, AgentConnection] = {}

    async def register_from_config(self, config: AppConfig) -> None:
        for instance in config.instances:
            url = instance.url or f"http://127.0.0.1:{instance.port}"
            for attempt in range(self.MAX_RETRIES):
                try:
                    await self.connect_agent(instance, url)
                    break
                except Exception as e:
                    if attempt < self.MAX_RETRIES - 1:
                        delay = self.RETRY_DELAYS[attempt]
                        print(f"  Retry {attempt + 1}/{self.MAX_RETRIES} for {instance.name}: {e} (next in {delay}s)")
                        await asyncio.sleep(delay)
                    else:
                        print(f"  Failed to connect {instance.name} after {self.MAX_RETRIES} attempts: {e}")
                        await self._repo.upsert(AgentRecord(
                            name=instance.name,
                            type=instance.type,
                            url=url,
                            port=instance.port,
                            skills_json=json.dumps(instance.skills),
                            status="error",
                            error_message=str(e),
                        ))

    async def connect_agent(self, instance: InstanceConfig, url: str) -> AgentConnection:
        http_client = httpx.AsyncClient(timeout=120.0)
        try:
            resolver = A2ACardResolver(http_client, url)
            card = await resolver.get_agent_card()
            if card.name in self._connections:
                return self._connections[card.name]
            conn = AgentConnection(card, url)
            self._connections[card.name] = conn

            await self._repo.upsert(AgentRecord(
                name=card.name,
                type=instance.type,
                url=url,
                port=instance.port,
                skills_json=json.dumps(instance.skills),
                status="connected",
                connected_at=datetime.now(timezone.utc).isoformat(),
                agent_card_json=self._card_to_json(card),
            ))
            print(f"Connected to {card.name} at {url}")
            return conn
        finally:
            await http_client.aclose()

    async def connect_agent_by_url(self, url: str, name: str | None = None) -> AgentConnection:
        http_client = httpx.AsyncClient(timeout=120.0)
        try:
            resolver = A2ACardResolver(http_client, url)
            card = await resolver.get_agent_card()
            if card.name in self._connections:
                return self._connections[card.name]
            conn = AgentConnection(card, url)
            self._connections[card.name] = conn

            await self._repo.upsert(AgentRecord(
                name=card.name,
                type=name or "unknown",
                url=url,
                port=0,
                skills_json=json.dumps([]),
                status="connected",
                connected_at=datetime.now(timezone.utc).isoformat(),
                agent_card_json=self._card_to_json(card),
            ))
            return conn
        finally:
            await http_client.aclose()

    async def disconnect_agent(self, name: str) -> bool:
        self._connections.pop(name, None)
        await self._repo.update_status(name, "disconnected")
        return True

    async def list_agents(self) -> list[AgentRecord]:
        records = await self._repo.list()
        for r in records:
            if r.status == "connected" and r.name not in self._connections:
                r.status = "disconnected"
        return records

    async def get_agent(self, name: str) -> AgentRecord | None:
        return await self._repo.get(name)

    def get_client(self, name: str) -> AgentConnection | None:
        return self._connections.get(name)

    async def close(self) -> None:
        for name in self._connections:
            await self._repo.update_status(name, "disconnected")
        self._connections.clear()

    @staticmethod
    def _card_to_json(card) -> str:
        skills = []
        for s in (card.skills or []):
            skills.append({
                "id": s.id, "name": s.name, "description": s.description,
                "tags": list(s.tags or []), "examples": list(s.examples or []),
            })
        interfaces = []
        for i in (card.supported_interfaces or []):
            interfaces.append({"url": i.url, "protocol_binding": i.protocol_binding})
        return json.dumps({
            "name": card.name, "description": card.description,
            "version": card.version, "url": getattr(card, "url", ""),
            "skills": skills, "interfaces": interfaces,
        }, ensure_ascii=False)
