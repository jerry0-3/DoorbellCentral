"""Tests for FSM transitions, atomic claim race conditions, strict/loose open, transfer, and lease watchdog."""

import asyncio
from typing import Any, Dict, Tuple

import httpx


async def setup_two_gates_and_two_users(
    client: httpx.AsyncClient, admin_headers: Dict[str, str]
) -> Dict[str, Any]:
    g_front = (
        await client.post(
            "/api/admin/gates",
            headers=admin_headers,
            json={
                "id": "przod",
                "display_name": "Brama przód",
                "ring_timeout_sec": 30,
                "transfer_timeout_sec": 5,
                "auto_hangup_after_open_sec": 0.2,
                "transfer_fallback_to_caller": True,
                "mailbox_enabled": True,
                "enabled": True,
            },
        )
    ).json()

    g_rear = (
        await client.post(
            "/api/admin/gates",
            headers=admin_headers,
            json={
                "id": "tyl",
                "display_name": "Brama tył",
                "ring_timeout_sec": 30,
                "transfer_timeout_sec": 5,
                "auto_hangup_after_open_sec": 0.0,
                "transfer_fallback_to_caller": False,
                "mailbox_enabled": False,
                "enabled": True,
            },
        )
    ).json()

    grp = (
        await client.post(
            "/api/admin/groups",
            headers=admin_headers,
            json={
                "name": "Domownicy",
                "description": "Pełny dostęp",
                "can_open_without_ring": True,
                "gate_ids": ["przod", "tyl"],
            },
        )
    ).json()

    async def pair(name: str, endpoint: str) -> Tuple[str, Dict[str, str]]:
        pt = (
            await client.post(
                "/api/admin/pairing-tokens",
                headers=admin_headers,
                json={"suggested_user_name": name, "group_ids": [grp["id"]], "ttl_minutes": 30},
            )
        ).json()
        reg = (
            await client.post(
                "/api/devices/register",
                json={"pairing_code": pt["code"], "up_endpoint": endpoint},
            )
        ).json()
        return reg["device_id"], {"Authorization": f"Bearer {reg['auth_token']}"}

    ania_id, ania_h = await pair("Ania", "http://10.47.34.96:8080/up_ania?up=1")
    tomek_id, tomek_h = await pair("Tomek", "http://10.47.34.96:8080/up_tomek?up=1")

    return {
        "front_secret": g_front["shared_secret"],
        "rear_secret": g_rear["shared_secret"],
        "group_id": grp["id"],
        "ania_id": ania_id,
        "ania_h": ania_h,
        "tomek_id": tomek_id,
        "tomek_h": tomek_h,
    }


async def test_concurrent_claim_race_yields_single_winner_and_409(test_env):
    client: httpx.AsyncClient = test_env["client"]
    push = test_env["push"]
    ctx = await setup_two_gates_and_two_users(client, test_env["admin_headers"])

    ring_resp = await client.post(
        "/internal/gates/przod/ring",
        headers={"X-Gate-Secret": ctx["front_secret"]},
        files={"snapshot": ("snap.jpg", b"\xff\xd8\xff\xe0FAKEJPEG", "image/jpeg")},
    )
    assert ring_resp.status_code == 200
    call_id = ring_resp.json()["call_id"]

    # Obie osoby dostają RING ze snapshot_url
    assert any(m["event"] == "RING" and m["snapshot_url"] for m in push.for_endpoint("http://10.47.34.96:8080/up_ania?up=1"))
    assert any(m["event"] == "RING" for m in push.for_endpoint("http://10.47.34.96:8080/up_tomek?up=1"))

    # Pobranie zdjęcia z kamery działa z autoryzacją
    snap_resp = await client.get(f"/api/calls/{call_id}/snapshot", headers=ctx["ania_h"])
    assert snap_resp.status_code == 200
    assert snap_resp.headers["content-type"] == "image/jpeg"
    assert snap_resp.content.startswith(b"\xff\xd8")

    push.clear()

    # Równoczesny wyścig claim między Anią a Tomkiem
    r1, r2 = await asyncio.gather(
        client.post(f"/api/calls/{call_id}/claim", headers=ctx["ania_h"]),
        client.post(f"/api/calls/{call_id}/claim", headers=ctx["tomek_h"]),
    )

    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [200, 409]

    winner_resp = r1 if r1.status_code == 200 else r2
    loser_resp = r2 if r1.status_code == 200 else r1
    winner_name = "Ania" if r1.status_code == 200 else "Tomek"
    loser_ep = (
        "http://10.47.34.96:8080/up_tomek?up=1"
        if winner_name == "Ania"
        else "http://10.47.34.96:8080/up_ania?up=1"
    )

    win_body = winner_resp.json()
    assert win_body["owner_token"]
    assert win_body["livekit_token"]
    assert win_body["state"] == "CLAIMED"

    lose_detail = loser_resp.json()["detail"]
    assert lose_detail["claimed_by"] == winner_name
    assert "już rozmawia" in lose_detail["message"]

    # Przegrany natychmiast dostaje cichy push CLAIMED zdejmujący powiadomienie z ekranu
    loser_pushes = push.for_endpoint(loser_ep)
    assert any(m["event"] == "CLAIMED" and m["by"] == winner_name for m in loser_pushes)


async def test_instant_open_from_notification_without_webrtc_and_410_after(test_env):
    client: httpx.AsyncClient = test_env["client"]
    push = test_env["push"]
    ctx = await setup_two_gates_and_two_users(client, test_env["admin_headers"])

    ring_resp = await client.post(
        "/internal/gates/przod/ring",
        headers={"X-Gate-Secret": ctx["front_secret"]},
    )
    call_id = ring_resp.json()["call_id"]
    push.clear()

    # Tomek klika "Otwórz" bezpośrednio z paska powiadomień (bez claim i bez owner_token)
    open_resp = await client.post(f"/api/calls/{call_id}/open", headers=ctx["tomek_h"])
    assert open_resp.status_code == 200
    assert open_resp.json()["status"] == "opened"

    # Wszystkie telefony dostają ENDED, żeby dzwonek natychmiast zniknął
    assert any(
        m["event"] == "ENDED" and m["by"] == "Tomek"
        for m in push.for_endpoint("http://10.47.34.96:8080/up_ania?up=1")
    )

    # Ponowne kliknięcie "Otwórz" lub "Odbierz" po zakończeniu zwraca 410 Gone (brak podwójnego impulsu!)
    second_open = await client.post(f"/api/calls/{call_id}/open", headers=ctx["ania_h"])
    assert second_open.status_code == 410

    late_claim = await client.post(f"/api/calls/{call_id}/claim", headers=ctx["ania_h"])
    assert late_claim.status_code == 410


async def test_strict_vs_loose_open_during_claimed_and_auto_hangup(test_env):
    client: httpx.AsyncClient = test_env["client"]
    admin_headers = test_env["admin_headers"]
    push = test_env["push"]
    gate_hub = test_env["app"].state.gate_hub
    ctx = await setup_two_gates_and_two_users(client, admin_headers)

    sent_gate_cmds = []
    orig_send = gate_hub.send_command

    async def _spy_send(gate_id: str, payload: dict) -> bool:
        sent_gate_cmds.append((gate_id, payload))
        return await orig_send(gate_id, payload)

    gate_hub.send_command = _spy_send

    call_id = (
        await client.post(
            "/internal/gates/przod/ring",
            headers={"X-Gate-Secret": ctx["front_secret"]},
        )
    ).json()["call_id"]

    claim = (await client.post(f"/api/calls/{call_id}/claim", headers=ctx["ania_h"])).json()
    owner_token = claim["owner_token"]

    # W domyślnym trybie ścisłym (strict) kliknięcie "Otwórz" z powiadomienia przez Tomka daje 409
    tomek_open = await client.post(f"/api/calls/{call_id}/open", headers=ctx["tomek_h"])
    assert tomek_open.status_code == 409
    assert tomek_open.json()["detail"]["claimed_by"] == "Ania"

    # Przełączenie w Panelu Admina na tryb luźny (loose) pozwala otworzyć i informuje Anię
    await client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "open_policy": "loose",
            "lease_ttl_sec": 15,
            "ntfy_broker_url": "http://10.47.34.96:8080",
            "central_public_url": "",
        },
    )
    tomek_loose = await client.post(f"/api/calls/{call_id}/open", headers=ctx["tomek_h"])
    assert tomek_loose.status_code == 200

    sent_gate_cmds.clear()
    push.clear()

    # Właścicielka (Ania) klika "Otwórz zamek" ze swoim owner_token -> brama się otwiera i auto-rozłącza po 0.2s
    ania_open = await client.post(
        f"/api/calls/{call_id}/open",
        headers=ctx["ania_h"],
        json={"owner_token": owner_token},
    )
    assert ania_open.status_code == 200
    assert ania_open.json()["auto_hangup_sec"] == 0.2

    await asyncio.sleep(0.35)
    # Sesja powinna być już automatycznie rozłączona (410 Gone przy próbie heartbeat)
    hb = await client.post(
        f"/api/calls/{call_id}/heartbeat",
        headers=ctx["ania_h"],
        json={"owner_token": owner_token},
    )
    assert hb.status_code == 410

    # KLUCZOWE: timer _run_auto_hangup NIE może anulować sam siebie przed wysłaniem leave_call i ENDED!
    leave_cmds = [p for gid, p in sent_gate_cmds if gid == "przod" and p.get("cmd") == "leave_call"]
    assert len(leave_cmds) == 1
    assert leave_cmds[0]["reason"] == "auto_hangup_after_open"
    ania_ended = [
        ev for ev in push.for_endpoint("http://10.47.34.96:8080/up_ania?up=1")
        if ev.get("event") == "ENDED"
    ]
    assert len(ania_ended) == 1
    assert ania_ended[0]["reason"] == "auto_hangup_after_open"


async def test_call_transfer_and_parallel_two_gates_isolation(test_env):
    client: httpx.AsyncClient = test_env["client"]
    push = test_env["push"]
    ctx = await setup_two_gates_and_two_users(client, test_env["admin_headers"])

    # Obie bramy dzwonią w tej samej chwili!
    front_call = (
        await client.post(
            "/internal/gates/przod/ring", headers={"X-Gate-Secret": ctx["front_secret"]}
        )
    ).json()["call_id"]
    rear_call = (
        await client.post(
            "/internal/gates/tyl/ring", headers={"X-Gate-Secret": ctx["rear_secret"]}
        )
    ).json()["call_id"]
    assert front_call != rear_call

    # Ania odbiera bramę przednią, Tomek odbiera bramę tylną równolegle bez kolizji
    ania_claim = await client.post(f"/api/calls/{front_call}/claim", headers=ctx["ania_h"])
    tomek_claim = await client.post(f"/api/calls/{rear_call}/claim", headers=ctx["tomek_h"])
    assert ania_claim.status_code == 200
    assert tomek_claim.status_code == 200

    # Tomek otwiera i kończy bramę tylną (auto_hangup_after_open_sec=0.0), brama przednia Ani nadal trwa!
    rear_open = await client.post(
        f"/api/calls/{rear_call}/open",
        headers=ctx["tomek_h"],
        json={"owner_token": tomek_claim.json()["owner_token"]},
    )
    assert rear_open.status_code == 200

    # Ania przekazuje rozmowę z bramy przedniej do Tomka
    push.clear()
    transfer_resp = await client.post(
        f"/api/calls/{front_call}/transfer",
        headers=ctx["ania_h"],
        json={
            "owner_token": ania_claim.json()["owner_token"],
            "target_device_id": ctx["tomek_id"],
        },
    )
    assert transfer_resp.status_code == 200

    # Tomek otrzymuje RING z flagą is_transfer=True i przejmuje połączenie
    tomek_pushes = push.for_endpoint("http://10.47.34.96:8080/up_tomek?up=1")
    assert any(m["event"] == "RING" and m.get("is_transfer") is True for m in tomek_pushes)

    tomek_takeover = await client.post(f"/api/calls/{front_call}/claim", headers=ctx["tomek_h"])
    assert tomek_takeover.status_code == 200
    new_token = tomek_takeover.json()["owner_token"]
    assert new_token != ania_claim.json()["owner_token"]

    hang = await client.post(
        f"/api/calls/{front_call}/hangup",
        headers=ctx["tomek_h"],
        json={"owner_token": new_token},
    )
    assert hang.status_code == 200


async def test_lease_watchdog_releases_gate_when_phone_loses_connection(test_env):
    client: httpx.AsyncClient = test_env["client"]
    app = test_env["app"]
    ctx = await setup_two_gates_and_two_users(client, test_env["admin_headers"])

    # Ustawiamy krótki Lease TTL na potrzeby szybkiego testu Watchdoga
    await app.state.db.set_setting("lease_ttl_sec", "1")

    call_id = (
        await client.post(
            "/internal/gates/przod/ring", headers={"X-Gate-Secret": ctx["front_secret"]}
        )
    ).json()["call_id"]

    claim = (await client.post(f"/api/calls/{call_id}/claim", headers=ctx["ania_h"])).json()
    assert app.state.coordinator.get_active_session("przod") is not None

    # Brak heartbeat przez > 1s -> Watchdog zwalnia zasób i zamyka sesję
    await asyncio.sleep(1.25)
    assert app.state.coordinator.get_active_session("przod") is None

    late_hb = await client.post(
        f"/api/calls/{call_id}/heartbeat",
        headers=ctx["ania_h"],
        json={"owner_token": claim["owner_token"]},
    )
    assert late_hb.status_code == 410


async def test_transfer_timeout_fallback_returns_call_to_original_caller(test_env):
    client: httpx.AsyncClient = test_env["client"]
    push = test_env["push"]
    admin_h = test_env["admin_headers"]
    ctx = await setup_two_gates_and_two_users(client, admin_h)

    # Skracamy transfer_timeout_sec do minimalnych 5s? W bazie możemy zaktualizować bezpośrednio do 1s w teście
    await test_env["app"].state.db.conn.execute(
        "UPDATE gates SET transfer_timeout_sec = 1 WHERE id = 'przod'"
    )
    await test_env["app"].state.db.conn.commit()

    call_id = (
        await client.post(
            "/internal/gates/przod/ring", headers={"X-Gate-Secret": ctx["front_secret"]}
        )
    ).json()["call_id"]

    ania_claim = (await client.post(f"/api/calls/{call_id}/claim", headers=ctx["ania_h"])).json()
    push.clear()

    await client.post(
        f"/api/calls/{call_id}/transfer",
        headers=ctx["ania_h"],
        json={
            "owner_token": ania_claim["owner_token"],
            "target_device_id": ctx["tomek_id"],
        },
    )

    # Tomek nie odbiera przez > 1s -> brama dzwoni z powrotem do Ani (is_transfer_fallback=True)
    await asyncio.sleep(1.2)
    ania_pushes = push.for_endpoint("http://10.47.34.96:8080/up_ania?up=1")
    assert any(m["event"] == "RING" and m.get("is_transfer_fallback") is True for m in ania_pushes)

    # Ania może z powrotem odebrać rozmowę
    reclaim = await client.post(f"/api/calls/{call_id}/claim", headers=ctx["ania_h"])
    assert reclaim.status_code == 200
