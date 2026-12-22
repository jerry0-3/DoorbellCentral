"""Tests for Gate WebSocket protocol, LiveKit signed webhook verification, and Admin CRUD/Backup."""

import base64
import hashlib
import json
import time

from fastapi.testclient import TestClient
import jwt

from app.config import Settings
from app.main import create_app
from tests.conftest import FakePushDispatcher


def test_gate_websocket_commands_and_livekit_webhook(tmp_path):
    push = FakePushDispatcher()
    settings = Settings(
        database_path=str(tmp_path / "ws_test.db"),
        admin_initial_password="admin_pw",
        livekit_api_key="lk_key",
        livekit_api_secret="lk_secret_abcdefghijklmnopqrstuvwxyz123456",
        watchdog_interval_sec=0.5,
    )
    app = create_app(settings=settings, seed_defaults=False, push_dispatcher=push)

    with TestClient(app) as tc:
        admin_token = tc.post("/api/admin/login", json={"password": "admin_pw"}).json()["token"]
        admin_h = {"Authorization": f"Bearer {admin_token}"}

        gate = tc.post(
            "/api/admin/gates",
            headers=admin_h,
            json={"id": "przod", "display_name": "Brama przód", "mailbox_enabled": True},
        ).json()
        secret = gate["shared_secret"]

        grp = tc.post(
            "/api/admin/groups",
            headers=admin_h,
            json={"name": "Domownicy", "can_open_without_ring": True, "gate_ids": ["przod"]},
        ).json()

        pt = tc.post(
            "/api/admin/pairing-tokens",
            headers=admin_h,
            json={"suggested_user_name": "Ania", "group_ids": [grp["id"]]},
        ).json()
        assert pt["qr_payload"]["pairing_code"] == pt["code"]
        assert pt["qr_payload"]["ntfy_url"] == "http://10.47.34.96:8080"

        reg = tc.post(
            "/api/devices/register",
            json={"pairing_code": pt["code"], "up_endpoint": "http://10.47.34.96:8080/up_a?up=1"},
        ).json()
        dev_id = reg["device_id"]
        dev_h = {"Authorization": f"Bearer {reg['auth_token']}"}

        with tc.websocket_connect(
            "/internal/gates/przod/ws", headers={"X-Gate-Secret": secret}
        ) as ws:
            ws.send_json(
                {
                    "type": "hello",
                    "capabilities": {"camera": True, "aec": True},
                    "mailbox_has_mail": True,
                }
            )
            ack = ws.receive_json()
            assert ack["cmd"] == "hello_ack"

            # Ping diagnostyczny bramy pokazuje ws_connected=True
            ping_http = tc.post(
                "/internal/gates/przod/ping", headers={"X-Gate-Secret": secret}
            ).json()
            assert ping_http["ws_connected"] is True

            # Testowe otwarcie bramy z Panelu Admina dociera natychmiast po WebSocket
            tc.post("/api/admin/gates/przod/test-unlock", headers=admin_h)
            unlock_cmd = ws.receive_json()
            assert unlock_cmd["cmd"] == "unlock"

            # Dzwonek + claim przez Anię -> brama dostaje ring_ended oraz join_call z tokenem JWT LiveKit
            call_id = tc.post(
                "/internal/gates/przod/ring", headers={"X-Gate-Secret": secret}
            ).json()["call_id"]
            claim = tc.post(f"/api/calls/{call_id}/claim", headers=dev_h).json()

            cmd1 = ws.receive_json()
            cmd2 = ws.receive_json()
            assert {cmd1["cmd"], cmd2["cmd"]} == {"ring_ended", "join_call"}
            join_msg = cmd2 if cmd2["cmd"] == "join_call" else cmd1
            assert join_msg["room_name"] == claim["room_name"]
            assert join_msg["livekit_token"]

            # Symulacja podpisanego webhooka LiveKit participant_left po zamknięciu rozmowy na telefonie
            webhook_body = json.dumps(
                {
                    "event": "participant_left",
                    "room": {"name": claim["room_name"]},
                    "participant": {"identity": f"device:{dev_id}"},
                }
            ).encode("utf-8")
            sha_b64 = base64.b64encode(hashlib.sha256(webhook_body).digest()).decode("ascii")
            wh_jwt = jwt.encode(
                {
                    "iss": settings.livekit_api_key,
                    "exp": int(time.time()) + 60,
                    "sha256": sha_b64,
                },
                settings.livekit_api_secret,
                algorithm="HS256",
            )
            wh_resp = tc.post(
                "/internal/livekit/webhook",
                content=webhook_body,
                headers={"Authorization": wh_jwt, "Content-Type": "application/json"},
            )
            assert wh_resp.status_code == 200

            # Brama natychmiast dostaje leave_call
            leave_msg = ws.receive_json()
            assert leave_msg["cmd"] == "leave_call"

        # Eksport backupu konfiguracji i zmiana hasła administratora
        backup = tc.get("/api/admin/backup/export", headers=admin_h).json()
        assert len(backup["gates"]) == 1
        assert len(backup["groups"]) == 1

        pw_change = tc.post(
            "/api/admin/settings/password",
            headers=admin_h,
            json={"current_password": "admin_pw", "new_password": "new_secure_password"},
        )
        assert pw_change.status_code == 200
        assert tc.post("/api/admin/login", json={"password": "admin_pw"}).status_code == 401
        assert tc.post("/api/admin/login", json={"password": "new_secure_password"}).status_code == 200
