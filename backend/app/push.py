"""Asynchronous UnifiedPush notification dispatcher (via LAN NTFY distributor)."""

import asyncio
import json
import logging
from typing import Any, Dict, Iterable, Optional

import httpx

logger = logging.getLogger("central.push")


class UnifiedPushDispatcher:
    """
    Sends compact JSON events directly to device UnifiedPush endpoints (on the LAN NTFY broker).
    Uses Content-Type: application/octet-stream so NTFY forwards raw UTF-8 JSON bytes
    directly to Android's UnifiedPush MessagingReceiver without parsing NTFY fields.
    """

    def __init__(self, client: Optional[httpx.AsyncClient] = None) -> None:
        self._external_client = client is not None
        self._client: Optional[httpx.AsyncClient] = client

    async def start(self) -> None:
        """Initializes the shared asynchronous HTTP client for LAN push delivery."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(3.0, connect=1.5))

    async def close(self) -> None:
        """Closes the internally managed HTTP client during application shutdown."""
        if self._client is not None and not self._external_client:
            await self._client.aclose()
            self._client = None

    async def send_one(self, endpoint: str, payload: Dict[str, Any]) -> bool:
        """Delivers a single UnifiedPush JSON payload to one device endpoint."""
        if not endpoint:
            return False
        if self._client is None:
            await self.start()
        assert self._client is not None

        raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            resp = await self._client.post(
                endpoint,
                content=raw_bytes,
                headers={"Content-Type": "application/octet-stream"},
            )
            if 200 <= resp.status_code < 300:
                return True
            logger.warning(
                "UnifiedPush endpoint returned HTTP %s for event=%s (%s)",
                resp.status_code,
                payload.get("event"),
                endpoint,
            )
            return False
        except httpx.HTTPError as err:
            logger.error(
                "Failed sending UnifiedPush event=%s to %s: %s",
                payload.get("event"),
                endpoint,
                err,
            )
            return False

    async def broadcast(
        self, endpoints: Iterable[str], payload: Dict[str, Any]
    ) -> Dict[str, bool]:
        """Dispatches a UnifiedPush JSON payload concurrently to multiple device endpoints."""
        unique_endpoints = [ep for ep in dict.fromkeys(endpoints) if ep]
        if not unique_endpoints:
            return {}

        results = await asyncio.gather(
            *(self.send_one(ep, payload) for ep in unique_endpoints),
            return_exceptions=False,
        )
        return dict(zip(unique_endpoints, results))
