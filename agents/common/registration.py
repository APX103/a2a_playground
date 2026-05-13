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
    max_retries: int = 5,
    retry_interval: float = 3.0,
) -> bool:
    """Register this agent with the Host.

    If the Host returns 409 (name already registered), we DELETE the old record
    and retry once.  For transient failures we back-off up to *max_retries* times.
    """
    payload = {
        "name": name,
        "type": agent_type,
        "port": port,
        "skills": skills,
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        for attempt in range(max_retries):
            try:
                resp = await client.post(f"{host_url}/api/agents/register", json=payload)
            except Exception as e:
                print(f"[Register] Attempt {attempt + 1}/{max_retries} failed: {e}")
                await asyncio.sleep(retry_interval * (attempt + 1))
                continue

            if resp.status_code == 200:
                print(f"[Register] Successfully registered with host as '{name}'")
                return True

            if resp.status_code == 409:
                err = resp.json().get("error", "")
                print(f"[Register] Conflict: {err}. Deleting old record and retrying...")
                try:
                    del_resp = await client.delete(f"{host_url}/api/agents/{name}")
                    if del_resp.status_code in (200, 404):
                        # Retry immediately once after deleting
                        resp2 = await client.post(f"{host_url}/api/agents/register", json=payload)
                        if resp2.status_code == 200:
                            print(f"[Register] Successfully re-registered with host as '{name}'")
                            return True
                        print(f"[Register] Re-registration failed: {resp2.text}")
                except Exception as e:
                    print(f"[Register] Error while deleting old record: {e}")
                return False

            print(f"[Register] Attempt {attempt + 1}/{max_retries} failed: {resp.status_code} {resp.text}")
            await asyncio.sleep(retry_interval * (attempt + 1))

    print(f"[Register] Could not register with host after {max_retries} attempts.")
    return False
