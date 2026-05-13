"""Data models for SQLite persistence."""

from __future__ import annotations

from pydantic import BaseModel


class AgentRecord(BaseModel):
    name: str
    type: str
    url: str
    port: int
    skills_json: str = "[]"
    status: str = "disconnected"
    connected_at: str | None = None
    agent_card_json: str = "{}"
    error_message: str | None = None
    secret: str = ""


class TaskRecord(BaseModel):
    id: int | None = None
    local_task_id: str
    server_task_id: str | None = None
    agent_name: str
    context_id: str | None = None
    state: str = "PENDING"
    created_at: str | None = None
    updated_at: str | None = None


class MessageRecord(BaseModel):
    id: int | None = None
    task_id: str
    role: str
    content: str
    timestamp: str | None = None


class TraceEvent(BaseModel):
    id: int | None = None
    task_id: str
    context_id: str | None = None
    timestamp: str | None = None
    event_type: str
    agent_name: str
    target_agent: str | None = None
    data_json: str = "{}"
    duration_ms: int | None = None
