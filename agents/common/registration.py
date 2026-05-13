"""Self-registration client used by agents to register with the Host."""

from __future__ import annotations

import asyncio

import httpx


async def register_with_host(
    host_url: str,
    name: str,
    agent_type: str,
    port: int,
    skills: list[dict],
    url: str = "",
    secret: str = "",
    max_retries: int = 5,
    retry_interval: float = 3.0,
) -> bool:
    """Register this agent with the Host.

    If *url* is provided, the Host will use it directly instead of deriving one
    from the request IP (useful when the agent is behind NAT or a proxy).

    If *secret* is provided and matches the Host's stored record, the registration
    is treated as an idempotent re-registration (e.g. agent restart) and will
    succeed without conflict.

    For legacy agents without a secret, a 409 conflict means the name is still
    held by a recent record on the Host.  We retry with backoff and let the Host
    decide when the old record becomes stale — we NEVER automatically DELETE
    another agent's registration.
    """
    payload = {
        "name": name,
        "type": agent_type,
        "port": port,
        "skills": skills,
    }
    if url:
        payload["url"] = url
    if secret:
        payload["secret"] = secret

    async with httpx.AsyncClient(timeout=30.0) as client:
        for attempt in range(max_retries):
            try:
                resp = await client.post(f"{host_url}/api/agents/register", json=payload)
            except Exception as e:
                print(f"[Register] Attempt {attempt + 1}/{max_retries} failed: {e}")
                await asyncio.sleep(retry_interval * (attempt + 1))
                continue

            if resp.status_code == 200:
                data = resp.json()
                if data.get("re_registered"):
                    print(f"[Register] Re-registered with host as '{name}' (secret matched)")
                else:
                    print(f"[Register] Successfully registered with host as '{name}'")
                return True

            if resp.status_code == 409:
                err = resp.json().get("error", "")
                if secret:
                    print(f"[Register] Conflict: {err}. Secret mismatch — will retry.")
                else:
                    print(f"[Register] Conflict: {err}. Waiting for stale record to expire — will retry.")
                # No automatic DELETE.  Just back off and retry.
                await asyncio.sleep(retry_interval * (attempt + 1))
                continue

            print(f"[Register] Attempt {attempt + 1}/{max_retries} failed: {resp.status_code} {resp.text}")
            await asyncio.sleep(retry_interval * (attempt + 1))

    print(f"[Register] Could not register with host after {max_retries} attempts.")
    return False
