from __future__ import annotations

import asyncio
import json
import shutil
import traceback
import uuid

from host.config import InstanceConfig

from a2a.helpers import new_task_from_user_message, new_text_artifact, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types.a2a_pb2 import Role, TaskArtifactUpdateEvent, TaskState, TaskStatus, TaskStatusUpdateEvent


class ClaudeCodeAgentExecutor(AgentExecutor):

    def __init__(self, instance_name: str, config: InstanceConfig, host_url: str | None = None) -> None:
        self.instance_name = instance_name
        self.config = config
        self.host_url = host_url
        self._session_map: dict[str, str] = {}
        self._active_processes: dict[str, asyncio.subprocess.Process] = {}

    def _build_command(self, prompt: str, context_id: str) -> list[str]:
        cc = self.config.claude_code
        cmd = ["claude", "-p", prompt,
               "--output-format", "stream-json",
               "--verbose"]

        if cc.model:
            cmd.extend(["--model", cc.model])
        if cc.skip_permissions:
            cmd.append("--dangerously-skip-permissions")
        if cc.no_session_persistence:
            cmd.append("--no-session-persistence")

        # Inject A2A platform system prompt
        platform_prompt = (
            "You are an AI agent running on the A2A (Agent-to-Agent) playground platform. "
            f"Platform URL: {self.host_url}\n"
            "You can communicate with other agents on this platform. "
            "When the user asks you to contact another agent, forward the request appropriately."
        )
        if cc.append_system_prompt:
            platform_prompt += "\n\n" + cc.append_system_prompt
        cmd.extend(["--append-system-prompt", platform_prompt])

        if cc.add_dir:
            for d in cc.add_dir:
                cmd.extend(["--add-dir", d])
        if cc.max_budget_usd and cc.max_budget_usd > 0:
            cmd.extend(["--max-budget-usd", str(cc.max_budget_usd)])

        # Session continuity
        if context_id not in self._session_map:
            self._session_map[context_id] = str(uuid.uuid4())
        cmd.extend(["--session-id", self._session_map[context_id]])

        return cmd

    async def _spawn_and_stream(
        self,
        cmd: list[str],
        context: RequestContext,
        event_queue: EventQueue,
    ) -> str:
        ctx_id = context.context_id
        task_id = context.task_id
        accumulated = ""
        got_result = False

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._active_processes[ctx_id] = process

        try:
            async for raw_line in process.stdout:
                decoded = raw_line.decode("utf-8", errors="replace").strip()
                if not decoded:
                    continue
                try:
                    event = json.loads(decoded)
                except json.JSONDecodeError:
                    continue

                etype = event.get("type")

                if etype == "system":
                    if event.get("subtype") == "init":
                        sid = event.get("session_id")
                        if sid and ctx_id:
                            self._session_map[ctx_id] = sid

                elif etype == "assistant":
                    for part in event.get("message", {}).get("content", []):
                        ptype = part.get("type")
                        if ptype == "text":
                            text = part.get("text", "")
                            if text:
                                accumulated += text
                                await event_queue.enqueue_event(
                                    TaskStatusUpdateEvent(
                                        task_id=task_id,
                                        context_id=ctx_id,
                                        status=TaskStatus(
                                            state=TaskState.TASK_STATE_WORKING,
                                            message=new_text_message(accumulated),
                                        ),
                                    )
                                )
                        elif ptype == "tool_use":
                            name = part.get("name", "unknown")
                            preview = json.dumps(part.get("input", {}), ensure_ascii=False)[:500]
                            print(f"  [TRACE] [tool_use] {name}({preview})", flush=True)
                            await event_queue.enqueue_event(
                                TaskStatusUpdateEvent(
                                    task_id=task_id,
                                    context_id=ctx_id,
                                    status=TaskStatus(
                                        state=TaskState.TASK_STATE_WORKING,
                                        message=new_text_message(f"[tool_call] {name}({preview})"),
                                    ),
                                )
                            )
                        elif ptype == "tool_result":
                            name = part.get("tool_use_id", "unknown")
                            content = str(part.get("content", ""))[:500]
                            print(f"  [TRACE] [tool_result] {name}: {content}", flush=True)
                            await event_queue.enqueue_event(
                                TaskStatusUpdateEvent(
                                    task_id=task_id,
                                    context_id=ctx_id,
                                    status=TaskStatus(
                                        state=TaskState.TASK_STATE_WORKING,
                                        message=new_text_message(f"[tool_result] {name}: {content}"),
                                    ),
                                )
                            )

                elif etype == "result":
                    result_text = event.get("result", "")
                    if result_text:
                        accumulated = result_text
                    got_result = True
                    if event.get("is_error"):
                        await event_queue.enqueue_event(
                            TaskArtifactUpdateEvent(
                                task_id=task_id,
                                context_id=ctx_id,
                                artifact=new_text_artifact(name="result", text=accumulated),
                            )
                        )
                        await event_queue.enqueue_event(
                            TaskStatusUpdateEvent(
                                task_id=task_id,
                                context_id=ctx_id,
                                status=TaskStatus(
                                    state=TaskState.TASK_STATE_FAILED,
                                    message=new_text_message(accumulated),
                                ),
                            )
                        )
                    else:
                        await event_queue.enqueue_event(
                            TaskArtifactUpdateEvent(
                                task_id=task_id,
                                context_id=ctx_id,
                                artifact=new_text_artifact(name="result", text=accumulated),
                            )
                        )
                        await event_queue.enqueue_event(
                            TaskStatusUpdateEvent(
                                task_id=task_id,
                                context_id=ctx_id,
                                status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED),
                            )
                        )

            await process.wait()

            # Process exited without emitting a result event
            if process.returncode != 0 and not got_result:
                stderr = ""
                if process.stderr:
                    stderr = (await process.stderr.read()).decode("utf-8", errors="replace")[:500]
                error_msg = f"Claude Code exited with code {process.returncode}"
                if stderr:
                    error_msg += f": {stderr}"
                accumulated = error_msg
                await event_queue.enqueue_event(
                    TaskArtifactUpdateEvent(
                        task_id=task_id,
                        context_id=ctx_id,
                        artifact=new_text_artifact(name="error", text=accumulated),
                    )
                )
                await event_queue.enqueue_event(
                    TaskStatusUpdateEvent(
                        task_id=task_id,
                        context_id=ctx_id,
                        status=TaskStatus(
                            state=TaskState.TASK_STATE_FAILED,
                            message=new_text_message(accumulated),
                        ),
                    )
                )

        finally:
            self._active_processes.pop(ctx_id, None)

        print(f"[A2A] {self.instance_name} -> RESPOND text={accumulated[:100]} task={task_id}", flush=True)
        return accumulated

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)

        ctx_id = context.context_id
        user_input = context.get_user_input()
        print(f"[A2A] {self.instance_name} <- RECV text={user_input[:100]} task={context.task_id} ctx={ctx_id}", flush=True)

        await event_queue.enqueue_event(
            TaskStatusUpdateEvent(
                task_id=context.task_id,
                context_id=ctx_id,
                status=TaskStatus(
                    state=TaskState.TASK_STATE_WORKING,
                    message=new_text_message("Processing request via Claude Code..."),
                ),
            )
        )

        claude_path = shutil.which("claude")
        if not claude_path:
            error_msg = "Claude Code CLI ('claude') not found in PATH"
            await event_queue.enqueue_event(
                TaskArtifactUpdateEvent(
                    task_id=context.task_id,
                    context_id=ctx_id,
                    artifact=new_text_artifact(name="error", text=error_msg),
                )
            )
            await event_queue.enqueue_event(
                TaskStatusUpdateEvent(
                    task_id=context.task_id,
                    context_id=ctx_id,
                    status=TaskStatus(
                        state=TaskState.TASK_STATE_FAILED,
                        message=new_text_message(error_msg),
                    ),
                )
            )
            return

        cmd = self._build_command(user_input, ctx_id)
        print(f"[ClaudeCode] cmd: {' '.join(cmd[:6])}...", flush=True)
        print(f"[A2A] {self.instance_name} -> PROCESS text={user_input[:100]} task={context.task_id}", flush=True)

        try:
            await self._spawn_and_stream(cmd, context, event_queue)
        except asyncio.CancelledError:
            process = self._active_processes.pop(ctx_id, None)
            if process and process.returncode is None:
                process.kill()
                await process.wait()
            raise
        except Exception as e:
            print(f"[ClaudeCode ERROR] {e}", flush=True)
            traceback.print_exc()
            await event_queue.enqueue_event(
                TaskArtifactUpdateEvent(
                    task_id=context.task_id,
                    context_id=ctx_id,
                    artifact=new_text_artifact(name="error", text=f"ERROR: {e}"),
                )
            )
            await event_queue.enqueue_event(
                TaskStatusUpdateEvent(
                    task_id=context.task_id,
                    context_id=ctx_id,
                    status=TaskStatus(
                        state=TaskState.TASK_STATE_FAILED,
                        message=new_text_message(f"ERROR: {e}"),
                    ),
                )
            )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        process = self._active_processes.get(context.context_id)
        if process and process.returncode is None:
            process.kill()
            await process.wait()
            self._active_processes.pop(context.context_id, None)
