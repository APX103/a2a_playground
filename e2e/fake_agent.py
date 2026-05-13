"""Configurable fake A2A agent for e2e tests.

Implements the same SSE JSON-RPC format as a real A2A server,
producing events with ``task`` and ``message`` payloads only
(to match the protobuf oneof fields on SendMessageResponse).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import AsyncIterator

import httpx
from a2a.helpers import new_text_message
from a2a.types import Role
from a2a.types.a2a_pb2 import SendMessageResponse, TaskState
from google.protobuf.json_format import MessageToDict
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route


@dataclass
class FakeAgentInfo:
    """Metadata returned when a FakeAgent is started."""

    name: str
    url: str
    received_messages: list[dict] = field(default_factory=list)


class FakeAgent:
    """Configurable fake A2A agent server.

    Modes
    -----
    * ``echo``    -- return ``echo: <user_text>`` in a message event
    * ``fixed``   -- return the value of *fixed_response*
    * ``task_only`` -- emit only task events (WORKING -> COMPLETED), no message
    * ``error``   -- return HTTP 500
    * ``tool_call`` -- call the Host API then reply with tool results
    * ``disconnect`` -- send 1 event then close the connection
    """

    def __init__(
        self,
        name: str = "agent-a",
        mode: str = "echo",
        fixed_response: str = "fixed response",
        host_url: str | None = None,
        tool_call_type: str | None = None,
        tool_call_target: str | None = None,
    ) -> None:
        self.name = name
        self.mode = mode
        self.fixed_response = fixed_response
        self.host_url = host_url
        self.tool_call_type = tool_call_type
        self.tool_call_target = tool_call_target
        self.received_messages: list[dict] = []
        self._reject_until = 0  # reject first N requests with 503

    # -- custom behaviour hooks ------------------------------------------

    def set_reject_until(self, n: int) -> "FakeAgent":
        """Reject the first *n* requests with HTTP 503."""
        self._reject_until = n
        return self

    # -- event construction (protobuf-based) -----------------------------

    def _make_message_event(self, text: str) -> dict:
        msg = new_text_message(text, role=Role.ROLE_AGENT)
        resp = SendMessageResponse()
        resp.message.CopyFrom(msg)
        return MessageToDict(resp, preserving_proto_field_name=True)

    def _make_task_event(
        self, state: TaskState.ValueType, task_id: str = "server-1"
    ) -> dict:
        resp = SendMessageResponse()
        resp.task.id = task_id
        resp.task.status.state = state
        return MessageToDict(resp, preserving_proto_field_name=True)

    # -- SSE streaming generators ----------------------------------------

    async def _generate_echo(self, user_text: str,
                             rpc_id: str | None = None,
                             is_jsonrpc: bool = False) -> AsyncIterator[str]:
        yield self._sse(self._make_message_event(f"echo: {user_text}"),
                         rpc_id=rpc_id, is_jsonrpc=is_jsonrpc)

    async def _generate_fixed(self,
                              rpc_id: str | None = None,
                              is_jsonrpc: bool = False) -> AsyncIterator[str]:
        yield self._sse(self._make_message_event(self.fixed_response),
                         rpc_id=rpc_id, is_jsonrpc=is_jsonrpc)

    async def _generate_task_only(self,
                                  rpc_id: str | None = None,
                                  is_jsonrpc: bool = False) -> AsyncIterator[str]:
        yield self._sse(self._make_task_event(TaskState.TASK_STATE_SUBMITTED),
                         rpc_id=rpc_id, is_jsonrpc=is_jsonrpc)
        yield self._sse(self._make_task_event(TaskState.TASK_STATE_WORKING),
                         rpc_id=rpc_id, is_jsonrpc=is_jsonrpc)
        yield self._sse(self._make_task_event(TaskState.TASK_STATE_COMPLETED),
                         rpc_id=rpc_id, is_jsonrpc=is_jsonrpc)

    async def _generate_disconnect(self,
                                   rpc_id: str | None = None,
                                   is_jsonrpc: bool = False) -> AsyncIterator[str]:
        yield self._sse(self._make_message_event("partial"),
                         rpc_id=rpc_id, is_jsonrpc=is_jsonrpc)
        return  # generator ends -> connection closes

    async def _generate_tool_call(
        self, user_text: str,
        rpc_id: str | None = None,
        is_jsonrpc: bool = False,
    ) -> AsyncIterator[str]:
        """Call Host API tools, then respond with aggregated results."""
        tool_results: list[str] = []
        tool_type = self.tool_call_type or "list_agents"
        target = self.tool_call_target or ""

        if self.host_url:
            async with httpx.AsyncClient(timeout=10.0) as http:
                if tool_type == "list_agents":
                    try:
                        resp = await http.get(f"{self.host_url}/api/agents")
                        if resp.status_code == 200:
                            agents = resp.json()
                            names = [a["name"] for a in agents]
                            tool_results.append(f"list_agents: {names}")
                    except Exception as exc:
                        tool_results.append(f"list_agents error: {exc}")

                elif tool_type == "send_to_agent":
                    try:
                        req = {
                            "jsonrpc": "2.0",
                            "id": "tool-call-1",
                            "method": "SendStreamingMessage",
                            "params": {
                                "message": {
                                    "role": "ROLE_USER",
                                    "parts": [{"text": user_text or "hello from tool_call"}],
                                },
                            },
                        }
                        async with http.stream(
                            "POST", f"{self.host_url}/agent/{target}",
                            json=req,
                            headers={
                                "Content-Type": "application/json",
                                "A2A-Version": "1.0",
                                "Accept": "text/event-stream",
                            },
                        ) as resp:
                            if resp.status_code != 200:
                                tool_results.append(
                                    f"send_to_agent error: status {resp.status_code}"
                                )
                            else:
                                async for line in resp.aiter_lines():
                                    line = line.strip()
                                    if not line or not line.startswith("data:"):
                                        continue
                                    rpc = json.loads(line[5:])
                                    evt = rpc.get("result", {})
                                    for key in ("message", "task", "statusUpdate", "artifactUpdate"):
                                        if key in evt:
                                            obj = evt[key]
                                            parts = []
                                            if key == "message":
                                                parts = obj.get("parts", [])
                                            elif key == "task":
                                                parts = obj.get("status", {}).get("message", {}).get("parts", [])
                                            elif key == "statusUpdate":
                                                parts = obj.get("status", {}).get("message", {}).get("parts", [])
                                            elif key == "artifactUpdate":
                                                parts = obj.get("artifact", {}).get("parts", [])
                                            text = "".join(p.get("text", "") for p in parts)
                                            if text:
                                                tool_results.append(f"send_to_agent({target}): {text}")
                    except Exception as exc:
                        tool_results.append(f"send_to_agent error: {exc}")

                elif tool_type == "get_agent_info":
                    try:
                        info_target = target or "agent-a"
                        resp = await http.get(
                            f"{self.host_url}/api/agents/{info_target}"
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            tool_results.append(
                                f"get_agent_info({info_target}): {json.dumps(data, ensure_ascii=False)}"
                            )
                        elif resp.status_code == 404:
                            tool_results.append(
                                f"get_agent_info: Agent '{info_target}' not found"
                            )
                    except Exception as exc:
                        tool_results.append(f"get_agent_info error: {exc}")

        combined = "\n".join(tool_results) if tool_results else "(no tools called)"
        yield self._sse(self._make_message_event(combined),
                         rpc_id=rpc_id, is_jsonrpc=is_jsonrpc)

    # -- request handler -------------------------------------------------

    async def _handle_post(self, request: Request) -> Response:
        # Reject first N requests if configured
        if self._reject_until > 0:
            self._reject_until -= 1
            return Response("service unavailable", status_code=503)

        body = await request.json()
        self.received_messages.append(body)

        # Error mode
        if self.mode == "error":
            return Response("internal server error", status_code=500)

        # Extract user text from the JSON-RPC envelope
        user_text = ""
        try:
            params = body.get("params", {})
            message = params.get("message", {})
            parts = message.get("parts", [])
            if parts:
                user_text = parts[0].get("text", "")
        except (AttributeError, IndexError):
            pass

        # Capture JSON-RPC id for response wrapping
        rpc_id = body.get("id")
        is_jsonrpc = body.get("jsonrpc") == "2.0"

        # Select the right generator
        generators = {
            "echo": self._generate_echo(user_text, rpc_id, is_jsonrpc),
            "fixed": self._generate_fixed(rpc_id, is_jsonrpc),
            "task_only": self._generate_task_only(rpc_id, is_jsonrpc),
            "disconnect": self._generate_disconnect(rpc_id, is_jsonrpc),
            "tool_call": self._generate_tool_call(user_text, rpc_id, is_jsonrpc),
        }
        gen = generators.get(self.mode, self._generate_echo(user_text, rpc_id, is_jsonrpc))

        return StreamingResponse(gen, media_type="text/event-stream")

    # -- Starlette app factory -------------------------------------------

    async def _handle_get_card(self, request: Request) -> Response:
        from a2a.server.request_handlers.response_helpers import agent_card_to_dict
        from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
        base_url = str(request.base_url).rstrip("/")
        card = AgentCard(
            name=self.name,
            description=f"Fake agent ({self.name})",
            version="0.1.0",
            default_input_modes=["text/plain"],
            default_output_modes=["text/plain"],
            capabilities=AgentCapabilities(streaming=True, extended_agent_card=False),
            supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", url=base_url, protocol_version="1.0")],
            skills=[AgentSkill(id="echo", name="Echo", description="Echo mode")],
        )
        return Response(json.dumps(agent_card_to_dict(card)), media_type="application/json", status_code=200)

    @property
    def app(self) -> Starlette:
        return Starlette(routes=[
            Route("/.well-known/agent-card.json", self._handle_get_card, methods=["GET"]),
            Route("/", self._handle_post, methods=["POST"]),
        ])

    # -- helpers ---------------------------------------------------------

    @staticmethod
    def _sse(event_dict: dict, rpc_id: str | None = None,
             is_jsonrpc: bool = False) -> str:
        if is_jsonrpc and rpc_id is not None:
            envelope = {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": event_dict,
            }
            return f"data: {json.dumps(envelope)}\n\n"
        return f"data: {json.dumps(event_dict)}\n\n"
