"""Tests for Polish public holidays routing, multi-button targeted ringing, and password confirmation."""

from datetime import date
import httpx

from app.holidays import (
    HOLIDAY_DAY_CODE,
    compute_easter_sunday,
    effective_routing_day,
    is_polish_public_holiday,
)


def test_polish_public_holidays_algorithm():
    # Wielkanoc 2026 wypada 5 kwietnia, Boże Ciało (czwartek) 4 czerwca
    assert compute_easter_sunday(2026) == date(2026, 4, 5)

    is_cc, cc_name = is_polish_public_holiday(date(2026, 6, 4))
    assert is_cc is True
    assert cc_name == "Boże Ciało"
    assert effective_routing_day(date(2026, 6, 4)) == (HOLIDAY_DAY_CODE, "Boże Ciało")

    # Wigilia od 2025 roku jest ustawowo wolna od pracy
    is_wig26, wig_name = is_polish_public_holiday(date(2026, 12, 24))
    assert is_wig26 is True
    assert wig_name == "Wigilia Bożego Narodzenia"
    assert is_polish_public_holiday(date(2024, 12, 24))[0] is False

    # Zwykły roboczy czwartek (11 czerwca 2026) -> dzień tygodnia 3 (czwartek)
    assert effective_routing_day(date(2026, 6, 11)) == (3, None)


async def test_holiday_routing_skips_office_and_matches_holiday_rule(test_env):
    client: httpx.AsyncClient = test_env["client"]
    admin_h = test_env["admin_headers"]

    await client.post(
        "/api/admin/gates",
        headers=admin_h,
        json={"id": "tyl", "display_name": "Brama tył"},
    )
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

    # Reguła #10: Pn–Pt (bez świąt PL!) -> Biuro
    await client.post(
        "/api/admin/routing-rules",
        headers=admin_h,
        json={
            "gate_id": "tyl",
            "name": "Biuro w dni robocze",
            "priority": 10,
            "days_of_week": [0, 1, 2, 3, 4],
            "start_time": "08:00",
            "end_time": "16:00",
            "notification_channel": "ring_biznes",
            "enabled": True,
            "steps": [{"delay_sec": 0, "group_id": grp_office["id"]}],
        },
    )
    # Reguła #20 (niższy priorytet, ale zawiera 7 = Święta PL!): Weekendy i święta -> Domownicy
    await client.post(
        "/api/admin/routing-rules",
        headers=admin_h,
        json={
            "gate_id": "tyl",
            "name": "Weekendy i Święta PL",
            "priority": 20,
            "days_of_week": [5, 6, 7],
            "start_time": "00:00",
            "end_time": "23:59",
            "notification_channel": "ring_tyl",
            "enabled": True,
            "steps": [{"delay_sec": 0, "group_id": grp_home["id"]}],
        },
    )

    # Zwykły czwartek 2026-06-11 o 10:00 -> dzwoni Biuro
    sim_workday = (
        await client.post(
            "/api/admin/routing/simulate",
            headers=admin_h,
            json={"gate_id": "tyl", "date_iso": "2026-06-11", "time_hhmm": "10:00"},
        )
    ).json()
    assert sim_workday["holiday_name"] is None
    assert sim_workday["matched_rule_name"] == "Biuro w dni robocze"

    # Boże Ciało (czwartek 2026-06-04) o 10:00 -> omija Biuro i dzwoni do Domowników!
    sim_holiday = (
        await client.post(
            "/api/admin/routing/simulate",
            headers=admin_h,
            json={"gate_id": "tyl", "date_iso": "2026-06-04", "time_hhmm": "10:00"},
        )
    ).json()
    assert sim_holiday["effective_day"] == 7
    assert sim_holiday["holiday_name"] == "Boże Ciało"
    assert sim_holiday["matched_rule_name"] == "Weekendy i Święta PL"


async def test_multibutton_targeted_vs_all_ringing_and_recipient_isolation(test_env):
    client: httpx.AsyncClient = test_env["client"]
    admin_h = test_env["admin_headers"]
    push = test_env["push"]

    gate = (
        await client.post(
            "/api/admin/gates",
            headers=admin_h,
            json={"id": "przod", "display_name": "Brama główna"},
        )
    ).json()
    secret = gate["shared_secret"]

    grp_f1 = (
        await client.post(
            "/api/admin/groups",
            headers=admin_h,
            json={"name": "Pierwsze piętro", "can_open_without_ring": True, "gate_ids": ["przod"]},
        )
    ).json()
    grp_f2 = (
        await client.post(
            "/api/admin/groups",
            headers=admin_h,
            json={"name": "Drugie piętro", "can_open_without_ring": True, "gate_ids": ["przod"]},
        )
    ).json()

    # Konfigurujemy dwa dedykowane przyciski na bramie 'przod'
    btn1_resp = await client.post(
        "/api/admin/gates/przod/buttons",
        headers=admin_h,
        json={
            "button_id": "pietro_1",
            "display_name": "Pierwsze piętro",
            "serial_code_hint": "000000000001",
            "group_ids": [grp_f1["id"]],
        },
    )
    assert btn1_resp.status_code == 201

    await client.post(
        "/api/admin/gates/przod/buttons",
        headers=admin_h,
        json={
            "button_id": "pietro_2",
            "display_name": "Drugie piętro",
            "serial_code_hint": "000000000002",
            "group_ids": [grp_f2["id"]],
        },
    )

    # Parujemy telefon Ani (1. piętro) i Tomka (2. piętro)
    pt_a = (
        await client.post(
            "/api/admin/pairing-tokens",
            headers=admin_h,
            json={"suggested_user_name": "Ania", "group_ids": [grp_f1["id"]]},
        )
    ).json()
    reg_a = (
        await client.post(
            "/api/devices/register",
            json={"pairing_code": pt_a["code"], "up_endpoint": "http://10.47.34.96:8080/up_f1?up=1"},
        )
    ).json()
    ania_h = {"Authorization": f"Bearer {reg_a['auth_token']}"}

    pt_t = (
        await client.post(
            "/api/admin/pairing-tokens",
            headers=admin_h,
            json={"suggested_user_name": "Tomek", "group_ids": [grp_f2["id"]]},
        )
    ).json()
    reg_t = (
        await client.post(
            "/api/devices/register",
            json={"pairing_code": pt_t["code"], "up_endpoint": "http://10.47.34.96:8080/up_f2?up=1"},
        )
    ).json()
    tomek_h = {"Authorization": f"Bearer {reg_t['auth_token']}"}

    # 1. Gość naciska przycisk "Pierwsze piętro" -> POST /internal/gates/przod/ring/pietro_1
    push.clear()
    ring_f1 = await client.post(
        "/internal/gates/przod/ring/pietro_1",
        headers={"X-Gate-Secret": secret},
    )
    assert ring_f1.status_code == 200
    call_f1 = ring_f1.json()["call_id"]
    assert ring_f1.json()["button_id"] == "pietro_1"

    # Tylko Ania (1. piętro) dostaje powiadomienie RING z tytułem "Brama główna — Pierwsze piętro"
    f1_pushes = push.for_endpoint("http://10.47.34.96:8080/up_f1?up=1")
    f2_pushes = push.for_endpoint("http://10.47.34.96:8080/up_f2?up=1")
    assert len(f1_pushes) == 1
    assert f1_pushes[0]["gate_name"] == "Brama główna — Pierwsze piętro"
    assert len(f2_pushes) == 0

    # Tomek (2. piętro) widzi w statusie bramy is_recipient=False i NIE może odebrać ani otworzyć cudzego dzwonka
    st_tomek = (await client.get("/api/gates/status", headers=tomek_h)).json()[0]
    assert st_tomek["active_call"]["target_name"] == "Pierwsze piętro"
    assert st_tomek["active_call"]["is_recipient"] is False
    assert (await client.post(f"/api/calls/{call_f1}/claim", headers=tomek_h)).status_code == 403
    assert (await client.post(f"/api/calls/{call_f1}/open", headers=tomek_h)).status_code == 403

    # Ania otwiera zamek z powiadomienia
    assert (await client.post(f"/api/calls/{call_f1}/open", headers=ania_h)).status_code == 200

    # 2. Gość naciska przycisk ogólny "wszyscy" (/internal/gates/przod/ring/all) -> dzwonią oba piętra!
    push.clear()
    ring_all = await client.post(
        "/internal/gates/przod/ring/all",
        headers={"X-Gate-Secret": secret},
    )
    assert ring_all.status_code == 200
    assert ring_all.json()["button_id"] is None
    assert len(push.for_endpoint("http://10.47.34.96:8080/up_f1?up=1")) == 1
    assert len(push.for_endpoint("http://10.47.34.96:8080/up_f2?up=1")) == 1


async def test_admin_password_change_requires_matching_confirmation(test_env):
    client: httpx.AsyncClient = test_env["client"]
    admin_h = test_env["admin_headers"]

    mismatch = await client.post(
        "/api/admin/settings/password",
        headers=admin_h,
        json={
            "current_password": "test_admin_password",
            "new_password": "super_haslo_1",
            "confirm_password": "super_haslo_2",
        },
    )
    assert mismatch.status_code == 400
