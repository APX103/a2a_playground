"""Unified A2A messaging with shared tool definitions."""

from __future__ import annotations

import json
import uuid
from typing import AsyncIterator

from a2a.helpers import new_text_message
from a2a.types import Message, Role, SendMessageRequest
from a2a.types.a2a_pb2 import TaskState

from host.core.registry import AgentConnection, Registry
from host.core.tracing import Tracer
from host.data.models import MessageRecord, TaskRecord
from host.data.repository import MessageRepo, TaskRepo


HOST_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_agents",
            "description": "List all available agents and their skills",
            "parameters": {"type": "object", "properties": {}},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "send_to_agent",
            "description": "Send a message to another agent via the host",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_name": {"type": "string", "description": "Target agent name"},
                    "message": {"type": "string", "description": "Message to send"},
                },
                "required": ["agent_name", "message"],
            },
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_agent_info",
            "description": "Get detailed info about a specific agent",
            "parameters": {
                "type": "object",
                "properties": {"agent_name": {"type": "string"}},
                "required": ["agent_name"],
            },
        }
    },
]


class MessageBus:
    def __init__(self, registry: Registry, tracer: Tracer,
                 message_repo: MessageRepo, task_repo: TaskRepo) -> None:
        self._registry = registry
        self._tracer = tracer
        self._msg_repo = message_repo
        self._task_repo = task_repo

    async def create_task(self, agent_name: str) -> TaskRecord:
        task = TaskRecord(local_task_id=str(uuid.uuid4()), agent_name=agent_name)
        await self._task_repo.create(task)
        return await self._task_repo.get(task.local_task_id)

    async def send(self, agent_name: str, target_name: str, text: str,
                   context_id: str | None = None) -> str:
        """Send a message, return the final text response."""
        result_parts: list[str] = []
        async for event in self.send_streaming(agent_name, target_name, text, context_id):
            if event.get("text"):
                result_parts.append(event["text"])
        return "\n".join(result_parts) if result_parts else "(empty)"

    async def send_streaming(self, agent_name: str, target_name: str, text: str,
                             context_id: str | None = None) -> AsyncIterator[dict]:
        """Streaming send. Yields events like {type, text, state, ...}."""
        conn = self._registry.get_client(target_name)
        if conn is None:
            available = list(self._registry._connections.keys())
            print(f"[WARN] Agent '{target_name}' not found. Available: {available}")
            yield {"type": "error", "text": f"Agent '{target_name}' not found"}
            return

        task = await self.create_task(f"{agent_name}->{target_name}")

        message_id = str(uuid.uuid4())
        message = new_text_message(text, role=Role.ROLE_USER)
        message.message_id = message_id
        if context_id:
            message.context_id = context_id
            existing = await self._task_repo.get_by_context(context_id)
            if existing:
                task = existing
            else:
                await self._task_repo.update(task.local_task_id, context_id=context_id)
                task.context_id = context_id

        yield {"type": "task_created", "task_id": task.local_task_id, "context_id": task.context_id}

        print(f"[A2A] -> SEND to={target_name} from={agent_name} text={text[:100]} task={task.local_task_id} ctx={task.context_id}", flush=True)
        await self._tracer.record_send(
            task.local_task_id, agent_name, target_name, text,
            message_id=message_id, context_id=task.context_id,
        )
        await self._msg_repo.append(MessageRecord(
            task_id=task.local_task_id, role="user", content=text,
        ))

        try:
            request = SendMessageRequest(message=message)
            last_state = None
            last_status_msg = ""
            last_artifact_text = ""
            client = conn.create_client()

            try:
                async for resp in client.send_message(request):
                    which = resp.WhichOneof("payload")
                    print(f"[STREAM] {target_name} <- {which}")

                    if which == "message":
                        response_text = self._extract_text(resp.message)
                        print(f"[A2A] <- RESPONSE from={target_name} text={response_text[:100]} task={task.local_task_id}", flush=True)
                        await self._msg_repo.append(MessageRecord(
                            task_id=task.local_task_id, role="agent", content=response_text,
                        ))
                        await self._tracer.record_response(
                            task.local_task_id, response_text, source="message",
                            context_id=task.context_id,
                        )
                        await self._task_repo.update(task.local_task_id, state="RESPONDED")
                        yield {"type": "response", "text": response_text}
                        return

                    elif which == "task":
                        t = resp.task
                        last_state = t.status.state
                        state_name = TaskState.Name(last_state)
                        await self._task_repo.update(
                            task.local_task_id, state=state_name,
                            server_task_id=t.id, context_id=t.context_id,
                        )
                        status_msg = self._extract_task_status_text(t)
                        if status_msg:
                            last_status_msg = status_msg
                        await self._tracer.record_task_update(
                            task.local_task_id, "", state_name,
                            server_task_id=t.id, context_id=task.context_id, message=status_msg,
                        )
                        yield {"type": "task_update", "state": state_name, "message": status_msg}

                    elif which == "status_update":
                        su = resp.status_update
                        last_state = su.status.state
                        state_name = TaskState.Name(last_state)
                        await self._task_repo.update(
                            task.local_task_id, state=state_name,
                            context_id=su.context_id,
                        )
                        status_msg = ""
                        if su.status and su.status.message:
                            status_msg = self._extract_text(su.status.message)
                        if status_msg:
                            last_status_msg = status_msg
                        await self._tracer.record_task_update(
                            task.local_task_id, "", state_name,
                            context_id=task.context_id, message=status_msg,
                        )
                        yield {"type": "task_update", "state": state_name, "message": status_msg}

                    elif which == "artifact_update":
                        au = resp.artifact_update
                        artifact_text = ""
                        for p in au.artifact.parts:
                            if p.text:
                                artifact_text = p.text
                        if artifact_text:
                            last_artifact_text = artifact_text
                        await self._tracer.record_artifact(
                            task.local_task_id, 0, artifact_text,
                            context_id=task.context_id,
                        )
                        yield {"type": "artifact", "text": artifact_text}

                # No direct message response — use last artifact or status text
                final_text = last_artifact_text or last_status_msg or "(empty)"
                final_state = TaskState.Name(last_state) if last_state else "unknown"
                print(f"[A2A] <- FALLBACK from={target_name} text={final_text[:100]} state={final_state} task={task.local_task_id}", flush=True)
                await self._msg_repo.append(MessageRecord(
                    task_id=task.local_task_id, role="agent", content=final_text,
                ))
                await self._tracer.record_response(
                    task.local_task_id, final_text, source="fallback",
                    context_id=task.context_id,
                )
                await self._task_repo.update(task.local_task_id, state="RESPONDED")
                yield {"type": "response", "text": final_text, "state": final_state}
            finally:
                try:
                    await client.close()
                except Exception:
                    pass

        except Exception as e:
            await self._task_repo.update(task.local_task_id, state="ERROR")
            await self._tracer.record_error(task.local_task_id, "EXCEPTION", str(e), context_id=task.context_id)
            yield {"type": "error", "text": f"Error: {e}"}

    @staticmethod
    def get_tool_definitions() -> list[dict]:
        return HOST_TOOLS

    @staticmethod
    async def handle_tool_call(tool_name: str, args: dict,
                               host_url: str | None) -> str:
        """Dispatch a tool call using the Host HTTP API."""
        if not host_url:
            return "(no host configured)"

        print(f"[A2A] TOOL_CALL {tool_name}({json.dumps(args, ensure_ascii=False)[:200]})", flush=True)
        import httpx
        try:
            async with httpx.AsyncClient(timeout=60.0) as http:
                if tool_name == "list_agents":
                    resp = await http.get(f"{host_url}/api/agents")
                    agents = resp.json()
                    lines = []
                    for a in agents:
                        lines.append(f"- {a['name']}: {a['description']} (URL: {a['url']})")
                    return "\n".join(lines) if lines else "(no agents)"

                elif tool_name == "send_to_agent":
                    return await send_message_to_agent(
                        host_url, args.get("agent_name", ""), args.get("message", "")
                    )

                elif tool_name == "get_agent_info":
                    resp = await http.get(f"{host_url}/api/agents/{args.get('agent_name', '')}")
                    if resp.status_code == 404:
                        return f"Agent '{args.get('agent_name', '')}' not found"
                    return json.dumps(resp.json(), indent=2, ensure_ascii=False)

                return f"Unknown tool: {tool_name}"
        except Exception as e:
            return f"Error calling {tool_name}: {e}"

    @staticmethod
    def _extract_text(message: Message) -> str:
        return "\n".join(p.text for p in message.parts if p.text) or "(empty)"

    @staticmethod
    def _extract_task_status_text(task) -> str:
        parts = []
        if task.status and task.status.message:
            parts = [p.text for p in task.status.message.parts if p.text]
        return "\n".join(parts) if parts else ""


async def send_message_to_agent(host_url: str, agent_name: str, message: str,
                                timeout: float = 120.0) -> str:
    """Standalone helper: send A2A message through Host proxy, return text."""
    req = {
        "jsonrpc": "2.0",
        "id": uuid.uuid4().hex[:12],
        "method": "SendStreamingMessage",
        "params": {
            "message": {
                "message_id": uuid.uuid4().hex,
                "role": "ROLE_USER",
                "parts": [{"text": message}],
            },
        },
    }
    url = f"{host_url}/agent/{agent_name}"
    result_text = ""

    import httpx
    async with httpx.AsyncClient(timeout=timeout) as http:
        async with http.stream("POST", url, json=req,
                               headers={
                                   "Content-Type": "application/json",
                                   "A2A-Version": "1.0",
                                   "Accept": "text/event-stream",
                               }) as resp:
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                rpc = json.loads(line[5:])
                evt = rpc.get("result", {})

                if "artifactUpdate" in evt:
                    au = evt["artifactUpdate"]
                    text = "".join(p.get("text", "") for p in au.get("artifact", {}).get("parts", []))
                    if text:
                        result_text = text
                elif "statusUpdate" in evt:
                    su = evt["statusUpdate"]
                    text = "".join(p.get("text", "") for p in su.get("status", {}).get("message", {}).get("parts", []))
                    if text:
                        result_text = text
                elif "message" in evt:
                    text = "".join(p.get("text", "") for p in evt["message"].get("parts", []))
                    if text:
                        result_text = text
                elif "task" in evt:
                    t = evt["task"]
                    text = "".join(p.get("text", "") for p in t.get("status", {}).get("message", {}).get("parts", []))
                    if text:
                        result_text = text

    return result_text or "(empty)"
