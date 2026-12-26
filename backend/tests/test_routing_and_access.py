"""Tests for per-gate access control (group_gates), schedule routing, cascade escalation, and mailbox alerts."""

import asyncio
import httpx

from app.routing import time_in_window


def test_time_window_including_overnight():
    assert time_in_window("08:00", "08:00", "16:00") is True
    assert time_in_window("16:00", "08:00", "16:00") is True
    assert time_in_window("16:01", "08:00", "16:00") is False
    # Przedział nocny 16:00 -> 08:00
    assert time_in_window("23:30", "16:00", "08:00") is True
    assert time_in_window("05:15", "16:00", "08:00") is True
    assert time_in_window("12:00", "16:00", "08:00") is False


async def test_per_gate_access_control_and_preview_without_extra_permission(test_env):
    client: httpx.AsyncClient = test_env["client"]
    admin_h = test_env["admin_headers"]

    g_front = (
        await client.post(
            "/api/admin/gates",
            headers=admin_h,
            json={"id": "przod", "display_name": "Brama przód", "mailbox_enabled": True},
        )
    ).json()
    g_rear = (
        await client.post(
            "/api/admin/gates",
            headers=admin_h,
            json={"id": "tyl", "display_name": "Brama tył", "mailbox_enabled": False},
        )
    ).json()

    # Grupa "Biuro" ma dostęp WYŁĄCZNIE do bramy tylnej i nie ma can_open_without_ring
    grp_office = (
        await client.post(
            "/api/admin/groups",
            headers=admin_h,
            json={
                "name": "Biuro",
                "description": "Tylko brama tył",
                "can_open_without_ring": False,
                "gate_ids": ["tyl"],
            },
        )
    ).json()

    pt = (
        await client.post(
            "/api/admin/pairing-tokens",
            headers=admin_h,
            json={"suggested_user_name": "Pracownik", "group_ids": [grp_office["id"]]},
        )
    ).json()
    reg = (
        await client.post(
            "/api/devices/register",
            json={"pairing_code": pt["code"], "up_endpoint": "http://10.47.34.96:8080/up_office?up=1"},
        )
    ).json()
    office_h = {"Authorization": f"Bearer {reg['auth_token']}"}

    # 1. Pracownik widzi wyłącznie bramę tylną w /api/gates/status
    status_resp = await client.get("/api/gates/status", headers=office_h)
    assert status_resp.status_code == 200
    visible_ids = [g["gate_id"] for g in status_resp.json()]
    assert visible_ids == ["tyl"]

    # 2. Podgląd wideo na bramie tylnej działa od razu (brak flagi can_preview — wystarczy dostęp do bramy!)
    prev_ok = await client.post("/api/gates/tyl/preview", headers=office_h)
    assert prev_ok.status_code == 200
    assert prev_ok.json()["state"] == "PREVIEW"

    # Zamykamy podgląd
    await client.post(
        f"/api/calls/{prev_ok.json()['call_id']}/hangup",
        headers=office_h,
        json={"owner_token": prev_ok.json()["owner_token"]},
    )

    # 3. Próba podglądu bramy przedniej -> 403 Forbidden
    prev_denied = await client.post("/api/gates/przod/preview", headers=office_h)
    assert prev_denied.status_code == 403

    # 4. Gdy ktoś dzwoni do bramy przedniej, Pracownik NIE dostaje powiadomienia i dostaje 403 na claim/open
    front_call = (
        await client.post(
            "/internal/gates/przod/ring",
            headers={"X-Gate-Secret": g_front["shared_secret"]},
        )
    ).json()["call_id"]

    assert (await client.post(f"/api/calls/{front_call}/claim", headers=office_h)).status_code == 403
    assert (await client.post(f"/api/calls/{front_call}/open", headers=office_h)).status_code == 403

    # 5. Bezpośrednie otwarcie bez dzwonka na bramie tylnej zwraca 403, bo can_open_without_ring=False
    assert (await client.post("/api/gates/tyl/unlock", headers=office_h)).status_code == 403
    _ = g_rear


async def test_schedule_simulator_cascade_escalation_and_mailbox_notifications(test_env):
    client: httpx.AsyncClient = test_env["client"]
    admin_h = test_env["admin_headers"]
    push = test_env["push"]

    gate = (
        await client.post(
            "/api/admin/gates",
            headers=admin_h,
            json={"id": "tyl", "display_name": "Brama tył", "mailbox_enabled": True},
        )
    ).json()

    grp_office = (
        await client.post(
            "/api/admin/groups",
            headers=admin_h,
            json={"name": "Biuro", "can_open_without_ring": False, "gate_ids": ["tyl"]},
        )
    ).json()
    grp_home = (
        await client.post(
            "/api/admin/groups",
            headers=admin_h,
            json={"name": "Domownicy", "can_open_without_ring": True, "gate_ids": ["tyl"]},
        )
    ).json()

    # Parujemy 1 telefon Biura i 1 telefon Domownika
    pt1 = (
        await client.post(
            "/api/admin/pairing-tokens",
            headers=admin_h,
            json={"suggested_user_name": "Biuro1", "group_ids": [grp_office["id"]]},
        )
    ).json()
    await client.post(
        "/api/devices/register",
        json={"pairing_code": pt1["code"], "up_endpoint": "http://10.47.34.96:8080/up_b1?up=1"},
    )

    pt2 = (
        await client.post(
            "/api/admin/pairing-tokens",
            headers=admin_h,
            json={"suggested_user_name": "Dom1", "group_ids": [grp_home["id"]]},
        )
    ).json()
    reg_home = (
        await client.post(
            "/api/devices/register",
            json={"pairing_code": pt2["code"], "up_endpoint": "http://10.47.34.96:8080/up_d1?up=1"},
        )
    ).json()
    home_h = {"Authorization": f"Bearer {reg_home['auth_token']}"}

    # Reguła 1 (pn-pt 08:00-16:00): 0s -> Biuro, 1s -> Domownicy
    await client.post(
        "/api/admin/routing-rules",
        headers=admin_h,
        json={
            "gate_id": "tyl",
            "name": "Godziny biurowe",
            "priority": 10,
            "days_of_week": [0, 1, 2, 3, 4],
            "start_time": "08:00",
            "end_time": "16:00",
            "notification_channel": "ring_biznes",
            "enabled": True,
            "steps": [
                {"delay_sec": 0, "group_id": grp_office["id"]},
                {"delay_sec": 1, "group_id": grp_home["id"]},
            ],
        },
    )
    # Reguła 2 (cały tydzień): 0s -> Domownicy
    rule_all = (
        await client.post(
            "/api/admin/routing-rules",
            headers=admin_h,
            json={
                "gate_id": "tyl",
                "name": "Po pracy i weekend",
                "priority": 20,
                "days_of_week": [0, 1, 2, 3, 4, 5, 6, 7],
                "start_time": "00:00",
                "end_time": "23:59",
                "notification_channel": "ring_tyl",
                "enabled": True,
                "steps": [
                    {"delay_sec": 0, "group_id": grp_home["id"]},
                ],
            },
        )
    ).json()

    # Symulator harmonogramu: wtorek 10:30 -> Godziny biurowe (2 fale)
    sim_work = (
        await client.post(
            "/api/admin/routing/simulate",
            headers=admin_h,
            json={"gate_id": "tyl", "day_of_week": 1, "time_hhmm": "10:30"},
        )
    ).json()
    assert sim_work["matched_rule_name"] == "Godziny biurowe"
    assert sim_work["notification_channel"] == "ring_biznes"
    assert [w["group_name"] for w in sim_work["waves"]] == ["Biuro", "Domownicy"]

    # Symulator harmonogramu: sobota 11:00 -> Po pracy i weekend (1 fala)
    sim_weekend = (
        await client.post(
            "/api/admin/routing/simulate",
            headers=admin_h,
            json={"gate_id": "tyl", "day_of_week": 5, "time_hhmm": "11:00"},
        )
    ).json()
    assert sim_weekend["matched_rule_id"] == rule_all["id"]
    assert [w["group_name"] for w in sim_weekend["waves"]] == ["Domownicy"]

    # Test kaskady eskalacji w czasie rzeczywistym (ustawiamy regułę całodobową 0s -> Biuro, 1s -> Domownicy)
    await client.put(
        f"/api/admin/routing-rules/{rule_all['id']}",
        headers=admin_h,
        json={
            "gate_id": "tyl",
            "name": "Test kaskady",
            "priority": 5,
            "days_of_week": [0, 1, 2, 3, 4, 5, 6, 7],
            "start_time": "00:00",
            "end_time": "23:59",
            "notification_channel": "ring_biznes",
            "enabled": True,
            "steps": [
                {"delay_sec": 0, "group_id": grp_office["id"]},
                {"delay_sec": 1, "group_id": grp_home["id"]},
            ],
        },
    )

    push.clear()
    await client.post("/internal/gates/tyl/ring", headers={"X-Gate-Secret": gate["shared_secret"]})

    # Od razu w 0s dzwoni tylko Biuro1, Dom1 jeszcze cisza
    assert len(push.for_endpoint("http://10.47.34.96:8080/up_b1?up=1")) == 1
    assert len(push.for_endpoint("http://10.47.34.96:8080/up_d1?up=1")) == 0

    # Po 1.15s eskalacja dociera do Dom1
    await asyncio.sleep(1.15)
    assert len(push.for_endpoint("http://10.47.34.96:8080/up_d1?up=1")) == 1

    # Test skrzynki na listy: kierujemy powiadomienia o poczcie tylko do Domowników
    await client.put(
        "/api/admin/gates/tyl/mailbox-routes",
        headers=admin_h,
        json={"group_ids": [grp_home["id"]]},
    )
    push.clear()

    mb_full = await client.post(
        "/internal/gates/tyl/mailbox",
        headers={"X-Gate-Secret": gate["shared_secret"]},
        json={"has_mail": True},
    )
    assert mb_full.status_code == 200
    assert mb_full.json()["has_mail"] is True

    # Tylko Dom1 dostaje MAILBOX_UPDATE (has_mail=True), a w /api/gates/status widać oczekujące listy
    assert len(push.for_endpoint("http://10.47.34.96:8080/up_b1?up=1")) == 0
    d1_mb = push.for_endpoint("http://10.47.34.96:8080/up_d1?up=1")
    assert len(d1_mb) == 1 and d1_mb[0]["event"] == "MAILBOX_UPDATE" and d1_mb[0]["has_mail"] is True

    gates_status = (await client.get("/api/gates/status", headers=home_h)).json()
    assert gates_status[0]["mailbox_has_mail"] is True

    # Po wyjęciu listów brama zgłasza has_mail=False -> push zdejmujący powiadomienie + czysty status w apce
    push.clear()
    await client.post(
        "/internal/gates/tyl/mailbox",
        headers={"X-Gate-Secret": gate["shared_secret"]},
        json={"has_mail": False},
    )
    d1_clear = push.for_endpoint("http://10.47.34.96:8080/up_d1?up=1")
    assert len(d1_clear) == 1 and d1_clear[0]["has_mail"] is False
    assert (await client.get("/api/gates/status", headers=home_h)).json()[0]["mailbox_has_mail"] is False
