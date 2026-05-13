from __future__ import annotations

import json
import traceback

from openai import AsyncOpenAI

from host.config import InstanceConfig

from a2a.helpers import new_task_from_user_message, new_text_artifact, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types.a2a_pb2 import Role, TaskArtifactUpdateEvent, TaskState, TaskStatus, TaskStatusUpdateEvent


class BridgeAdapter:
    def __init__(self, config: InstanceConfig, host_url: str | None = None) -> None:
        self.model = config.raw_llm.get("model") or config.name
        self.host_url = host_url

        oc = config.openclaw
        base_url = oc.url or config.llm.api_base
        headers = {}
        if oc.agent_id and oc.url:
            headers["x-openclaw-agent-id"] = oc.agent_id

        self.client = AsyncOpenAI(
            api_key=config.llm.api_key,
            base_url=base_url,
            default_headers=headers if headers else None,
            timeout=300.0,
        )

    async def invoke(self, messages: list[dict], on_tool_call=None) -> str:
        from host.core.messaging import MessageBus

        tools = MessageBus.get_tool_definitions() if self.host_url else []

        system_msg = {
            "role": "system",
            "content": (
                f"This is an A2A playground platform. "
                f"See {self.host_url}/api/capabilities for details. "
                "You can use the provided tools to list agents, get agent info, and send messages to other agents."
            ),
        }
        full_messages = [system_msg] + messages

        if not tools:
            response = await self.client.chat.completions.create(
                model=self.model, messages=full_messages,
            )
            return response.choices[0].message.content or ""

        response = await self.client.chat.completions.create(
            model=self.model, messages=full_messages, tools=tools,
        )

        max_rounds = 5
        for _ in range(max_rounds):
            choice = response.choices[0]
            if not choice.message.tool_calls:
                return choice.message.content or ""

            full_messages.append(choice.message)

            for tool_call in choice.message.tool_calls:
                fn_name = tool_call.function.name
                try:
                    args = json.loads(tool_call.function.arguments)
                except json.JSONDecodeError:
                    args = {}

                if on_tool_call:
                    await on_tool_call("call", fn_name, args)

                result = await MessageBus.handle_tool_call(fn_name, args, self.host_url)

                if on_tool_call:
                    await on_tool_call("result", fn_name, result)

                full_messages.append({
                    "role": "tool",
                    "content": str(result),
                    "tool_call_id": tool_call.id,
                })

            response = await self.client.chat.completions.create(
                model=self.model, messages=full_messages, tools=tools,
            )

        return response.choices[0].message.content or "(max tool rounds reached)"


class BridgeAgentExecutor(AgentExecutor):
    def __init__(self, instance_name: str, config: InstanceConfig, host_url: str | None = None) -> None:
        self.instance_name = instance_name
        self.config = config
        self.host_url = host_url
        self.adapter: BridgeAdapter | None = None
        self._history: dict[str, list[dict]] = {}

    async def _ensure_adapter(self) -> BridgeAdapter:
        if self.adapter is None:
            self.adapter = BridgeAdapter(self.config, host_url=self.host_url)
        return self.adapter

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)

        adapter = await self._ensure_adapter()

        ctx_id = context.context_id
        if ctx_id not in self._history:
            self._history[ctx_id] = []

        user_input = context.get_user_input()
        print(f"[A2A] {self.instance_name} <- RECV text={user_input[:100]} task={context.task_id} ctx={ctx_id}", flush=True)
        self._history[ctx_id].append({"role": "user", "content": user_input})

        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=context.task_id,
                context_id=context.context_id,
                status=TaskStatus(
                    state=TaskState.TASK_STATE_WORKING,
                    message=new_text_message("Processing request via bridge..."),
                ),
            )
        )

        async def on_tool_call(phase: str, fn_name: str, data) -> None:
            if phase == "call":
                text = f"[tool_call] {fn_name}({json.dumps(data, ensure_ascii=False)})"
            else:
                preview = str(data)[:1000] if len(str(data)) > 1000 else str(data)
                text = f"[tool_result] {fn_name}: {preview}"
            print(f"  [TRACE] {text}", flush=True)
            await event_queue.enqueue_event(
                TaskStatusUpdateEvent(
                    task_id=context.task_id,
                    context_id=context.context_id,
                    status=TaskStatus(
                        state=TaskState.TASK_STATE_WORKING,
                        message=new_text_message(text),
                    ),
                )
            )

        try:
            result = await adapter.invoke(
                self._history[ctx_id],
                on_tool_call=on_tool_call,
            )
        except Exception as e:
            print(f"[Bridge ERROR] {e}", flush=True)
            traceback.print_exc()
            result = f"ERROR: {e}"

        self._history[ctx_id].append({"role": "assistant", "content": result})
        print(f"[A2A] {self.instance_name} -> RESPOND text={result[:100]} task={context.task_id}", flush=True)

        await event_queue.enqueue_event(
            TaskArtifactUpdateEvent(
                task_id=context.task_id,
                context_id=context.context_id,
                artifact=new_text_artifact(name="result", text=result),
            )
        )

        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=context.task_id,
                context_id=context.context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_INPUT_REQUIRED),
            )
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("Cancellation not supported")
