"""Agent registration, discovery, and lifecycle management."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.helpers import new_text_message
from a2a.types import Role, SendMessageRequest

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

    # ------------------------------------------------------------------
    #  New self-registration flow
    # ------------------------------------------------------------------

    async def register_agent(
        self,
        name: str,
        agent_type: str,
        url: str,
        port: int,
        skills: list[dict],
        secret: str = "",
        stale_seconds: int = 300,
    ) -> AgentConnection:
        """Full self-registration: validate -> discover -> ping -> persist -> connect.

        If *secret* is provided and matches the existing record, the registration is
        treated as an idempotent re-registration (e.g. agent restart).

        If the agent has no *secret* and the existing record is stale (not updated
        within *stale_seconds*), the old record is overwritten silently.
        """

        # 1. uniqueness / idempotency check
        existing = await self._repo.get(name)
        if existing is not None:
            if secret and existing.secret == secret:
                # Idempotent re-registration: same agent restarting.
                # Re-validate it just like a fresh registration.
                pass
            elif not secret and stale_seconds > 0 and existing.connected_at:
                # Legacy agent without secret: allow overwrite if stale.
                try:
                    last = datetime.fromisoformat(existing.connected_at)
                    age = (datetime.now(timezone.utc) - last).total_seconds()
                except Exception:
                    age = float("inf")
                if age >= stale_seconds:
                    pass  # overwrite stale record
                else:
                    raise ValueError(f"Agent '{name}' already registered")
            else:
                raise ValueError(f"Agent '{name}' already registered")

        # 2. discovery: fetch agent card
        http_client = httpx.AsyncClient(timeout=10.0)
        try:
            resolver = A2ACardResolver(http_client, url)
            card = await resolver.get_agent_card()
        except Exception as e:
            raise ValueError(f"Cannot fetch agent card: {e}")
        finally:
            await http_client.aclose()

        # 3. message validation: send a light-weight A2A ping
        conn = AgentConnection(card, url)
        client = conn.create_client()
        try:
            request = SendMessageRequest(message=new_text_message("__A2A_REGISTER_PING__", role=Role.ROLE_USER))
            async with asyncio.timeout(10):
                async for _resp in client.send_message(request):
                    # first valid event means the channel works
                    break
        except asyncio.TimeoutError:
            raise ValueError("Agent unreachable: timeout waiting for A2A response")
        except Exception as e:
            raise ValueError(f"Agent unreachable: {e}")
        finally:
            try:
                await client.close()
            except Exception:
                pass

        # 4. refresh in-memory connections (remove stale same-name entry if any)
        self._connections.pop(name, None)
        self._connections[name] = conn

        # 5. persist to DB
        await self._repo.upsert(AgentRecord(
            name=name,
            type=agent_type,
            url=url,
            port=port,
            skills_json=json.dumps(skills),
            status="connected",
            connected_at=datetime.now(timezone.utc).isoformat(),
            agent_card_json=self._card_to_json(card),
            secret=secret,
        ))

        action = "Re-registered" if existing is not None else "Registered"
        print(f"{action} agent {name} at {url}")
        return conn

    async def restore_connections(self) -> None:
        """On host startup, reconnect agents that were previously connected in DB."""
        records = await self._repo.list(status="connected")
        for r in records:
            url = r.url
            for attempt in range(self.MAX_RETRIES):
                try:
                    http_client = httpx.AsyncClient(timeout=10.0)
                    try:
                        resolver = A2ACardResolver(http_client, url)
                        card = await resolver.get_agent_card()
                        self._connections[r.name] = AgentConnection(card, url)
                        print(f"Restored connection to {r.name} at {url}")
                        break
                    finally:
                        await http_client.aclose()
                except Exception as e:
                    if attempt < self.MAX_RETRIES - 1:
                        delay = self.RETRY_DELAYS[attempt]
                        print(f"  Retry {attempt + 1}/{self.MAX_RETRIES} for {r.name}: {e} (next in {delay}s)")
                        await asyncio.sleep(delay)
                    else:
                        print(f"  Failed to restore {r.name} after {self.MAX_RETRIES} attempts: {e}")
                        await self._repo.update_status(r.name, "disconnected", error=str(e))

    # ------------------------------------------------------------------
    #  Legacy / internal helpers
    # ------------------------------------------------------------------

    async def register_from_config(self, config: AppConfig) -> None:
        """Deprecated: Host no longer scans config.yaml for instances."""
        for instance in getattr(config, "instances", []):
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
