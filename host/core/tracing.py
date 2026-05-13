"""Trace event collection, formatting, and query."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from host.data.models import TraceEvent
from host.data.repository import TraceRepo


class Tracer:
    def __init__(self, trace_repo: TraceRepo) -> None:
        self._repo = trace_repo

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    async def record_send(self, task_id: str, agent_name: str, target: str,
                          message: str, context_id: str | None = None, **extra) -> None:
        data = {"message": message}
        data.update(extra)
        await self._repo.append(TraceEvent(
            task_id=task_id, context_id=context_id, timestamp=self._now(),
            event_type="send", agent_name=agent_name, target_agent=target,
            data_json=json.dumps(data, ensure_ascii=False),
        ))

    async def record_task_created(self, task_id: str, server_task_id: str,
                                  context_id: str) -> None:
        await self._repo.append(TraceEvent(
            task_id=task_id, context_id=context_id, timestamp=self._now(),
            event_type="task_created", agent_name="",
            data_json=json.dumps({"server_task_id": server_task_id, "context_id": context_id}),
        ))

    async def record_task_update(self, task_id: str, old_state: str,
                                 new_state: str, context_id: str | None = None, **extra) -> None:
        data = {"old_state": old_state, "new_state": new_state}
        data.update(extra)
        await self._repo.append(TraceEvent(
            task_id=task_id, context_id=context_id, timestamp=self._now(),
            event_type="task_update", agent_name="",
            data_json=json.dumps(data, ensure_ascii=False),
        ))

    async def record_artifact(self, task_id: str, part_index: int, text: str,
                              context_id: str | None = None) -> None:
        await self._repo.append(TraceEvent(
            task_id=task_id, context_id=context_id, timestamp=self._now(),
            event_type="artifact", agent_name="",
            data_json=json.dumps({"part_index": part_index, "text": text}, ensure_ascii=False),
        ))

    async def record_response(self, task_id: str, full_text: str,
                              context_id: str | None = None, **extra) -> None:
        data = {"full_text": full_text}
        data.update(extra)
        await self._repo.append(TraceEvent(
            task_id=task_id, context_id=context_id, timestamp=self._now(),
            event_type="response", agent_name="",
            data_json=json.dumps(data, ensure_ascii=False),
        ))

    async def record_error(self, task_id: str, code: str, message: str,
                           context_id: str | None = None) -> None:
        await self._repo.append(TraceEvent(
            task_id=task_id, context_id=context_id, timestamp=self._now(),
            event_type="error", agent_name="",
            data_json=json.dumps({"code": code, "message": message}),
        ))

    async def get_timeline(self, task_id: str) -> list[TraceEvent]:
        return await self._repo.get_by_task(task_id)

    async def get_timeline_by_context(self, context_id: str) -> list[TraceEvent]:
        return await self._repo.get_by_context(context_id)

    async def get_debug_trace(self, task_id: str) -> str:
        events = await self._repo.get_by_task(task_id)
        return self._format_events(events)

    async def get_debug_trace_by_context(self, context_id: str) -> str:
        events = await self._repo.get_by_context(context_id)
        return self._format_events(events)

    def _format_events(self, events: list[TraceEvent]) -> str:
        if not events:
            return "(no trace yet)"
        lines = []
        for ev in events:
            ts = self._format_time(ev.timestamp)
            data = json.loads(ev.data_json)
            if ev.event_type == "send":
                lines.append(f"[{ts}] SEND: {data.get('message', '')}")
                if data.get("message_id"):
                    lines.append(f"  message_id={data['message_id']} context_id={data.get('context_id')}")
            elif ev.event_type == "task_created":
                lines.append(f"[{ts}] TASK_CREATED: task_id={data.get('server_task_id')} context_id={data.get('context_id')}")
            elif ev.event_type == "task_update":
                line = f"[{ts}] STATE: {data.get('new_state', '?')}"
                if data.get("message"):
                    line += f" | {data['message']}"
                lines.append(line)
                if data.get("task_id"):
                    lines.append(f"  task_id={data['task_id']} context_id={data.get('context_id')}")
            elif ev.event_type == "artifact":
                lines.append(f"[{ts}] ARTIFACT ({data.get('name', '?')}): {data.get('text', '')}")
            elif ev.event_type == "response":
                lines.append(f"[{ts}] RESPONSE ({data.get('source', '?')}): {data.get('full_text', '')}")
            elif ev.event_type == "error":
                lines.append(f"[{ts}] ERROR: {data.get('message', '')}")
        return "\n".join(lines)

    async def get_recent_by_agent(self, agent_name: str, limit: int = 20) -> list[TraceEvent]:
        return await self._repo.get_by_agent(agent_name, limit)

    @staticmethod
    def _format_time(ts: str | None) -> str:
        if not ts:
            return "??:??:??"
        try:
            dt = datetime.fromisoformat(ts)
            return dt.strftime("%H:%M:%S")
        except (ValueError, TypeError):
            return "??:??:??"
