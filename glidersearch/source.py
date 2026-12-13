"""Where raw metadata comes from: the live BODC API or a saved snapshot."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Protocol

import httpx


class MetadataSource(Protocol):
    async def campaigns(self) -> list[dict]: ...
    async def deployment_info(self, deployment_id: str) -> dict | None: ...


class HttpSource:
    """Reads the public metadata API, politely: bounded concurrency, retries, timeouts."""

    def __init__(self, base_url: str, concurrency: int = 8, retries: int = 3, timeout: float = 30.0):
        self.base_url = base_url if base_url.endswith("/") else base_url + "/"
        self._sem = asyncio.Semaphore(concurrency)
        self._retries = retries
        self._client = httpx.AsyncClient(
            timeout=timeout, headers={"User-Agent": "glidersearch/0.1 (metadata index)"}
        )

    async def _get(self, path: str) -> dict:
        async with self._sem:
            for attempt in range(self._retries):
                try:
                    r = await self._client.get(self.base_url + path)
                    if r.status_code >= 500:
                        raise httpx.HTTPStatusError("server error", request=r.request, response=r)
                    r.raise_for_status()
                    return r.json()
                except (httpx.TransportError, httpx.HTTPStatusError):
                    if attempt == self._retries - 1:
                        raise
                    await asyncio.sleep(2**attempt)
        raise RuntimeError("unreachable")

    async def campaigns(self) -> list[dict]:
        return (await self._get("inventory/campaigns")).get("campaigns", [])

    async def deployment_info(self, deployment_id: str) -> dict | None:
        doc = await self._get(f"deployments/info/{deployment_id}")
        rows = doc.get("EGODeployment") or []
        return rows[0] if rows else None

    async def aclose(self) -> None:
        await self._client.aclose()


class FileSource:
    """Reads a snapshot saved in the same shape as the API (used by tests and offline demos)."""

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)

    async def campaigns(self) -> list[dict]:
        return json.loads((self.dir / "campaigns.json").read_text())["campaigns"]

    async def deployment_info(self, deployment_id: str) -> dict | None:
        path = self.dir / "info" / f"{deployment_id}.json"
        if not path.exists():
            return None
        rows = json.loads(path.read_text()).get("EGODeployment") or []
        return rows[0] if rows else None

    async def aclose(self) -> None:
        return None
