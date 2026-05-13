from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


class LLMConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.model: str = data.get("model", "gpt-4o")
        self.api_base: str = data.get("api_base", "https://api.openai.com/v1")
        self.api_key: str = data.get("api_key", os.environ.get("OPENAI_API_KEY", ""))


class OpenClawConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.url: str = data.get("url", "")
        self.agent_id: str = data.get("agent_id", "")


class ClaudeCodeConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.model: str = data.get("model", "")
        self.allowed_tools: list[str] = data.get("allowed_tools", [])
        self.append_system_prompt: str = data.get("append_system_prompt", "")
        self.skip_permissions: bool = data.get("skip_permissions", True)
        self.no_session_persistence: bool = data.get("no_session_persistence", True)
        self.add_dir: list[str] = data.get("add_dir", [])
        self.max_budget_usd: float = data.get("max_budget_usd", 0.0)


class InstanceConfig:
    def __init__(self, data: dict[str, Any], global_llm: dict[str, Any] | None = None) -> None:
        self.name: str = data["name"]
        self.port: int = data["port"]
        self.type: str = data.get("type", "helloworld")
        # Explicit URL overrides the default http://127.0.0.1:{port}
        self.url: str | None = data.get("url")
        # Host platform endpoint this agent should register with
        self.host_url: str | None = data.get("host_url")
        self.peers: list[str] = data.get("peers", [])
        self.skills: list[dict] = data.get("skills", [])
        # Optional registration secret for idempotent re-registration
        self.secret: str = data.get("secret", "")
        raw_instance_llm = data.get("llm", {})
        instance_llm = {**(global_llm or {}), **raw_instance_llm}
        self.llm = LLMConfig(instance_llm)
        # Preserve raw instance llm so callers can tell which fields were explicitly set
        self.raw_llm: dict[str, Any] = raw_instance_llm
        self.openclaw = OpenClawConfig(data.get("openclaw", {}))
        self.claude_code = ClaudeCodeConfig(data.get("claude_code", {}))


class HostConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.host: str = data.get("host", "127.0.0.1")
        self.port: int = data.get("port", 7860)
        self.database_path: str = data.get("database_path", "./data/a2a.db")
        self.admin_token: str = data.get("admin_token", "")
        self.page_size: int = data.get("page_size", 20)
        self.agent_stale_seconds: int = data.get("agent_stale_seconds", 300)


class AppConfig:
    def __init__(self, path: str | Path = "config.yaml") -> None:
        with open(path) as f:
            raw = yaml.safe_load(f) or {}
        global_llm = raw.get("llm", {})
        self.llm = LLMConfig(global_llm)
        self.host = HostConfig(raw.get("host", {}))


_config: AppConfig | None = None


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    global _config
    _config = AppConfig(path)
    return _config


def get_config() -> AppConfig:
    if _config is None:
        return load_config()
    return _config


def load_instance_config(path: str | Path) -> InstanceConfig:
    """Load a single agent instance config from its own YAML file."""
    with open(path) as f:
        raw = yaml.safe_load(f) or {}
    return InstanceConfig(raw)
