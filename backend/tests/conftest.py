"""Shared test fixtures for DoorbellCentral backend test suite."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.push import UnifiedPushDispatcher


@dataclass
class RecordedPush:
    endpoint: str
    payload: Dict[str, Any]


class FakePushDispatcher(UnifiedPushDispatcher):
    """In-memory UnifiedPush spy capturing every dispatched notification."""

    def __init__(self) -> None:
        super().__init__(client=None)
        self.messages: List[RecordedPush] = field(default_factory=list)
        self.messages = []

    async def start(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def send_one(self, endpoint: str, payload: Dict[str, Any]) -> bool:
        self.messages.append(RecordedPush(endpoint=endpoint, payload=dict(payload)))
        return True

    async def broadcast(
        self, endpoints: Iterable[str], payload: Dict[str, Any]
    ) -> Dict[str, bool]:
        unique = [ep for ep in dict.fromkeys(endpoints) if ep]
        for ep in unique:
            await self.send_one(ep, payload)
        return {ep: True for ep in unique}

    def for_endpoint(self, endpoint: str) -> List[Dict[str, Any]]:
        return [m.payload for m in self.messages if m.endpoint == endpoint]

    def clear(self) -> None:
        self.messages.clear()


@pytest.fixture
def fake_push() -> FakePushDispatcher:
    return FakePushDispatcher()


@pytest.fixture
async def test_env(tmp_path: Path, fake_push: FakePushDispatcher):
    """Creates a clean FastAPI app instance with a temporary SQLite DB and fast watchdog."""
    db_file = tmp_path / "test_central.db"
    settings = Settings(
        database_path=str(db_file),
        central_lan_ip="10.47.34.46",
        central_port=8000,
        admin_initial_password="test_admin_password",
        livekit_api_key="lk_test_key",
        livekit_api_secret="lk_test_secret_0123456789abcdef0123456789",
        ntfy_broker_url="http://10.47.34.96:8080",
        watchdog_interval_sec=0.05,
    )
    app = create_app(settings=settings, seed_defaults=False, push_dispatcher=fake_push)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://10.47.34.46:8000"
        ) as client:
            login_resp = await client.post(
                "/api/admin/login", json={"password": "test_admin_password"}
            )
            assert login_resp.status_code == 200
            admin_token = login_resp.json()["token"]
            yield {
                "app": app,
                "client": client,
                "push": fake_push,
                "admin_headers": {"Authorization": f"Bearer {admin_token}"},
                "settings": settings,
            }
