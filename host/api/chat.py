"""Chat API — SSE streaming endpoint wrapping MessageBus.send_streaming."""

from __future__ import annotations

import json

from starlette.requests import Request
from starlette.responses import StreamingResponse

from host.core.messaging import MessageBus


def create_chat_route(message_bus: MessageBus):
    async def chat_handler(request: Request):
        body = await request.json()
        agent_name = body.get("agent_name", "")
        message = body.get("message", "")
        context_id = body.get("context_id")

        async def event_stream():
            try:
                async for event in message_bus.send_streaming(
                    "user", agent_name, message, context_id
                ):
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'type': 'error', 'text': str(e)})}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return [("/api/chat", chat_handler, ["POST"])]
