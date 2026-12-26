"""Admin Panel REST API for full database-driven management of DoorbellCentral."""

from datetime import date
import sqlite3
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status

from app.api.deps import (
    ADMIN_COOKIE_NAME,
    get_coordinator,
    get_db,
    get_gate_hub,
    get_push,
    require_admin,
)
from app.db import Database
from app.fsm import CallCoordinator
from app.gate_hub import GateConnectionHub
from app.holidays import list_holidays_for_api
from app.models import (
    AdminLoginRequest,
    AdminPasswordChangeRequest,
    AdminTestRingRequest,
    BackupImportRequest,
    DeviceAdminUpdateRequest,
    GateButtonUpdateRequest,
    GateButtonUpsertRequest,
    GateCreateRequest,
    GateUpdateRequest,
    GroupUpsertRequest,
    MailboxRoutesUpdateRequest,
    PairingTokenCreateRequest,
    RoutingRuleUpsertRequest,
    RoutingSimulateRequest,
    SystemSettingsUpdateRequest,
)
from app.push import UnifiedPushDispatcher
from app.routing import resolve_routing_plan
from app.security import create_admin_jwt, hash_password, verify_password

router = APIRouter(prefix="/api/admin", tags=["admin"])


# =====================================================================
# Authentication & Session
# =====================================================================

@router.post("/login")
async def admin_login(
    req: AdminLoginRequest,
    response: Response,
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Authenticates an administrator and sets an HttpOnly session JWT cookie."""
    stored_hash = await db.get_setting("admin_password_hash")
    if not verify_password(req.password, stored_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Nieprawidłowe hasło administratora",
        )
    jwt_secret = await db.get_setting("admin_jwt_secret")
    token = create_admin_jwt(jwt_secret, ttl_hours=168)
    response.set_cookie(
        key=ADMIN_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=168 * 3600,
        path="/",
    )
    return {"status": "ok", "token": token}


@router.post("/logout")
async def admin_logout(response: Response) -> Dict[str, str]:
    """Clears the administrator session cookie."""
    response.delete_cookie(key=ADMIN_COOKIE_NAME, path="/")
    return {"status": "ok"}


@router.get("/me")
async def admin_me(_admin: bool = Depends(require_admin)) -> Dict[str, Any]:
    """Verifies the active administrator session."""
    return {"authenticated": True, "role": "admin"}


# =====================================================================
# Dashboard
# =====================================================================

@router.get("/dashboard")
async def get_dashboard(
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    gate_hub: GateConnectionHub = Depends(get_gate_hub),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Returns live system overview: gates, online state, active calls, stats, and recent audit logs."""
    gates = await db.list_gates()
    devices = await db.list_devices()
    groups = await db.list_groups()
    recent_logs = await db.list_event_logs(limit=20)

    gate_cards = []
    for g in gates:
        gid = g["id"]
        active = coordinator.get_active_session(gid)
        gate_cards.append(
            {
                **g,
                "online": gate_hub.is_online(gid),
                "last_seen_at": gate_hub.get_last_seen(gid),
                "mailbox_group_ids": await db.get_mailbox_route_groups(gid),
                "buttons": await db.list_gate_buttons(gid),
                "active_call": (
                    {
                        "call_id": active.call_id,
                        "state": active.state,
                        "owner_name": active.owner_name,
                        "started_at": active.started_at,
                        "button_id": active.button_id,
                        "target_name": active.target_name,
                    }
                    if active
                    else None
                ),
            }
        )

    return {
        "gates": gate_cards,
        "stats": {
            "total_gates": len(gates),
            "online_gates": sum(1 for g in gate_cards if g["online"]),
            "total_devices": len(devices),
            "active_devices": sum(1 for d in devices if d["enabled"]),
            "total_groups": len(groups),
            "gates_with_mail": sum(
                1 for g in gates if g["mailbox_enabled"] and g["mailbox_has_mail"]
            ),
        },
        "recent_logs": recent_logs,
        "central_base_url": await coordinator.get_effective_base_url(),
        "ntfy_broker_url": await db.get_setting("ntfy_broker_url"),
    }


# =====================================================================
# Gates Management & Live Diagnostics
# =====================================================================

@router.get("/gates")
async def admin_list_gates(
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    gate_hub: GateConnectionHub = Depends(get_gate_hub),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> List[Dict[str, Any]]:
    """Lists all configured gates enriched with live WebSocket status, buttons, and active calls."""
    gates = await db.list_gates()
    out = []
    for g in gates:
        gid = g["id"]
        active = coordinator.get_active_session(gid)
        out.append(
            {
                **g,
                "online": gate_hub.is_online(gid),
                "last_seen_at": gate_hub.get_last_seen(gid),
                "mailbox_group_ids": await db.get_mailbox_route_groups(gid),
                "buttons": await db.list_gate_buttons(gid),
                "active_call": (
                    {
                        "call_id": active.call_id,
                        "state": active.state,
                        "owner_name": active.owner_name,
                        "started_at": active.started_at,
                        "button_id": active.button_id,
                        "target_name": active.target_name,
                    }
                    if active
                    else None
                ),
            }
        )
    return out


@router.post("/gates", status_code=status.HTTP_201_CREATED)
async def admin_create_gate(
    req: GateCreateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Registers a new gate and returns its one-time generated `shared_secret`."""
    if await db.get_gate(req.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Brama o ID '{req.id}' już istnieje",
        )
    gate, raw_secret = await db.create_gate(req.model_dump())
    await db.log_event("ADMIN_GATE_CREATED", gate_id=req.id)
    return {"gate": gate, "shared_secret": raw_secret}


@router.put("/gates/{gate_id}")
async def admin_update_gate(
    gate_id: str,
    req: GateUpdateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Updates timeouts, mailbox flag, display name, and enabled state for a gate."""
    updated = await db.update_gate(gate_id, req.model_dump())
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    return updated


@router.post("/gates/{gate_id}/rotate-secret")
async def admin_rotate_gate_secret(
    gate_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Generates and stores a fresh shared secret for the specified gate SBC."""
    new_secret = await db.rotate_gate_secret(gate_id)
    if not new_secret:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    await db.log_event("ADMIN_GATE_SECRET_ROTATED", gate_id=gate_id)
    return {"gate_id": gate_id, "shared_secret": new_secret}


@router.delete("/gates/{gate_id}")
async def admin_delete_gate(
    gate_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Deletes a gate and cascades removal of its buttons, routes, and permissions."""
    if not await db.delete_gate(gate_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    await db.log_event("ADMIN_GATE_DELETED", gate_id=gate_id)
    return {"status": "deleted"}


@router.post("/gates/{gate_id}/test-unlock")
async def admin_test_gate_unlock(
    gate_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    gate_hub: GateConnectionHub = Depends(get_gate_hub),
) -> Dict[str, Any]:
    """Sends a live test unlock command over WebSocket to verify gate relay actuation."""
    gate = await db.get_gate(gate_id)
    if not gate:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    sent = await gate_hub.send_command(
        gate_id, {"cmd": "unlock", "call_id": None, "actor": "Panel Admina"}
    )
    await db.log_event("ADMIN_TEST_UNLOCK", gate_id=gate_id, actor_name="Admin", details={"sent": sent})
    return {"status": "ok", "gate_online": sent}


@router.post("/gates/{gate_id}/test-ring")
async def admin_test_gate_ring(
    gate_id: str,
    body: Optional[AdminTestRingRequest] = Body(default=None),
    _admin: bool = Depends(require_admin),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Simulates a doorbell ring (general or targeted multi-button) from the Admin Panel."""
    btn_id = body.button_id if body else None
    return await coordinator.trigger_ring(gate_id, snapshot_bytes=None, button_id=btn_id)


@router.get("/gates/{gate_id}/buttons")
async def admin_list_gate_buttons(
    gate_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists all multi-button intercom targets configured for `gate_id`."""
    if not await db.get_gate(gate_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    return await db.list_gate_buttons(gate_id)


@router.post("/gates/{gate_id}/buttons", status_code=status.HTTP_201_CREATED)
async def admin_create_gate_button(
    gate_id: str,
    req: GateButtonUpsertRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Creates or updates a multi-button intercom target and its default recipient groups."""
    if not await db.get_gate(gate_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    try:
        return await db.upsert_gate_button(
            gate_id=gate_id,
            button_id=req.button_id,
            display_name=req.display_name.strip(),
            serial_code_hint=req.serial_code_hint.strip().upper(),
            group_ids=req.group_ids,
        )
    except sqlite3.IntegrityError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Wskazano nieistniejącą grupę użytkowników",
        ) from err


@router.put("/gates/{gate_id}/buttons/{button_id}")
async def admin_update_gate_button(
    gate_id: str,
    button_id: str,
    req: GateButtonUpdateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Updates display name, serial code hint, and recipient groups for a gate button."""
    if not await db.get_gate_button(gate_id, button_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Przycisk nie istnieje")
    return await db.upsert_gate_button(
        gate_id=gate_id,
        button_id=button_id,
        display_name=req.display_name.strip(),
        serial_code_hint=req.serial_code_hint.strip().upper(),
        group_ids=req.group_ids,
    )


@router.delete("/gates/{gate_id}/buttons/{button_id}")
async def admin_delete_gate_button(
    gate_id: str,
    button_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Deletes a gate button target and any routing rules scoped specifically to it."""
    if not await db.delete_gate_button(gate_id, button_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Przycisk nie istnieje")
    return {"status": "deleted"}


# =====================================================================
# User Groups & Gate Access (`group_gates`)
# =====================================================================

@router.get("/groups")
async def admin_list_groups(
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists all user groups along with their accessible `gate_ids`."""
    return await db.list_groups()


@router.post("/groups", status_code=status.HTTP_201_CREATED)
async def admin_create_group(
    req: GroupUpsertRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Creates a new user group with per-gate access permissions."""
    try:
        return await db.create_group(
            req.name, req.description, req.can_open_without_ring, req.gate_ids
        )
    except sqlite3.IntegrityError as err:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Grupa o takiej nazwie już istnieje lub wskazano nieistniejącą bramę",
        ) from err


@router.put("/groups/{group_id}")
async def admin_update_group(
    group_id: int,
    req: GroupUpsertRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Updates an existing user group's metadata, direct-unlock flag, and gate list."""
    try:
        updated = await db.update_group(
            group_id, req.name, req.description, req.can_open_without_ring, req.gate_ids
        )
    except sqlite3.IntegrityError as err:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Konflikt nazwy grupy lub przypisanych bram",
        ) from err
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grupa nie istnieje")
    return updated


@router.delete("/groups/{group_id}")
async def admin_delete_group(
    group_id: int,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Deletes a user group and removes associated memberships and routing steps."""
    if not await db.delete_group(group_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grupa nie istnieje")
    return {"status": "deleted"}


# =====================================================================
# Devices & Pairing Codes (QR Payload)
# =====================================================================

@router.get("/devices")
async def admin_list_devices(
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists all paired mobile devices with their group memberships and effective gate access."""
    return await db.list_devices()


@router.put("/devices/{device_id}")
async def admin_update_device(
    device_id: str,
    req: DeviceAdminUpdateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Updates a paired device's display name, enabled state, and group memberships."""
    updated = await db.update_device_admin(
        device_id, req.user_name, req.enabled, req.group_ids
    )
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Urządzenie nie istnieje")
    return updated


@router.delete("/devices/{device_id}")
async def admin_delete_device(
    device_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Revokes and permanently removes a paired mobile device."""
    if not await db.delete_device(device_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Urządzenie nie istnieje")
    return {"status": "deleted"}


@router.post("/devices/{device_id}/test-push")
async def admin_test_device_push(
    device_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    push: UnifiedPushDispatcher = Depends(get_push),
) -> Dict[str, Any]:
    """Sends a diagnostic UnifiedPush TEST notification to verify NTFY delivery to a phone."""
    device = await db.get_device_with_permissions(device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Urządzenie nie istnieje")
    delivered = await push.send_one(
        device["up_endpoint"],
        {
            "event": "TEST",
            "message": f"Test połączenia UnifiedPush dla {device['user_name']}",
        },
    )
    return {"status": "ok", "delivered": delivered}


@router.get("/pairing-tokens")
async def admin_list_pairing_tokens(
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> List[Dict[str, Any]]:
    """Lists recent one-time pairing codes enriched with ready-to-encode QR payloads."""
    tokens = await db.list_pairing_tokens()
    base_url = await coordinator.get_effective_base_url()
    ntfy_url = await db.get_setting("ntfy_broker_url")
    for t in tokens:
        t["qr_payload"] = {
            "central_url": base_url,
            "pairing_code": t["code"],
            "suggested_name": t["suggested_user_name"],
            "ntfy_url": ntfy_url,
        }
    return tokens


@router.post("/pairing-tokens", status_code=status.HTTP_201_CREATED)
async def admin_create_pairing_token(
    req: PairingTokenCreateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Generates a single-use QR pairing token bound to initial user groups."""
    token = await db.create_pairing_token(
        req.suggested_user_name, req.group_ids, req.ttl_minutes
    )
    base_url = await coordinator.get_effective_base_url()
    ntfy_url = await db.get_setting("ntfy_broker_url")
    token["qr_payload"] = {
        "central_url": base_url,
        "pairing_code": token["code"],
        "suggested_name": token["suggested_user_name"],
        "ntfy_url": ntfy_url,
    }
    return token


@router.delete("/pairing-tokens/{code}")
async def admin_delete_pairing_token(
    code: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Revokes an unused or expired pairing token."""
    if not await db.delete_pairing_token(code):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kod nie istnieje")
    return {"status": "deleted"}


# =====================================================================
# Routing Rules, Mailbox Routes & Schedule Simulator
# =====================================================================

@router.get("/routing-rules")
async def admin_list_routing_rules(
    gate_id: Optional[str] = Query(default=None),
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Lists schedule routing rules and cascade steps, optionally filtered by `gate_id`."""
    return await db.list_routing_rules(gate_id)


@router.post("/routing-rules", status_code=status.HTTP_201_CREATED)
async def admin_create_routing_rule(
    req: RoutingRuleUpsertRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Creates a prioritized schedule routing rule with one or more cascade escalation steps."""
    if not await db.get_gate(req.gate_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    return await db.create_routing_rule(req.model_dump())


@router.put("/routing-rules/{rule_id}")
async def admin_update_routing_rule(
    rule_id: int,
    req: RoutingRuleUpsertRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Updates an existing schedule routing rule and replaces its cascade steps."""
    updated = await db.update_routing_rule(rule_id, req.model_dump())
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reguła nie istnieje")
    return updated


@router.delete("/routing-rules/{rule_id}")
async def admin_delete_routing_rule(
    rule_id: int,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Deletes a schedule routing rule."""
    if not await db.delete_routing_rule(rule_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reguła nie istnieje")
    return {"status": "deleted"}


@router.get("/gates/{gate_id}/mailbox-routes")
async def admin_get_mailbox_routes(
    gate_id: str,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Returns group IDs subscribed to mailbox notifications for `gate_id`."""
    return {"gate_id": gate_id, "group_ids": await db.get_mailbox_route_groups(gate_id)}


@router.put("/gates/{gate_id}/mailbox-routes")
async def admin_set_mailbox_routes(
    gate_id: str,
    req: MailboxRoutesUpdateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Replaces the list of user groups receiving mailbox notifications for `gate_id`."""
    if not await db.get_gate(gate_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")
    group_ids = await db.set_mailbox_route_groups(gate_id, req.group_ids)
    return {"gate_id": gate_id, "group_ids": group_ids}


@router.get("/holidays")
async def admin_list_polish_holidays(
    year: int = Query(default_factory=lambda: date.today().year, ge=2020, le=2100),
    _admin: bool = Depends(require_admin),
) -> Dict[str, Any]:
    """Returns all Polish statutory public holidays calculated for `year`."""
    return {"year": year, "holidays": list_holidays_for_api(year)}


@router.post("/routing/simulate")
async def admin_simulate_routing(
    req: RoutingSimulateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Dry-runs the routing engine for a given gate, button, date/day, and time without sending pushes."""
    if not await db.get_gate(req.gate_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brama nie istnieje")

    sim_date: Optional[date] = None
    if req.date_iso:
        try:
            sim_date = date.fromisoformat(req.date_iso)
        except ValueError as err:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Nieprawidłowa data ISO"
            ) from err

    plan = await resolve_routing_plan(
        db,
        req.gate_id,
        button_id=req.button_id,
        day_of_week=None if sim_date else req.day_of_week,
        for_date=sim_date,
        time_hhmm=req.time_hhmm,
    )
    return {
        "gate_id": plan.gate_id,
        "button_id": plan.button_id,
        "target_display_name": plan.target_display_name,
        "effective_day": plan.effective_day,
        "holiday_name": plan.holiday_name,
        "matched_rule_id": plan.matched_rule_id,
        "matched_rule_name": plan.matched_rule_name,
        "notification_channel": plan.notification_channel,
        "waves": [
            {
                "delay_sec": w.delay_sec,
                "group_id": w.group_id,
                "group_name": w.group_name,
                "devices": [
                    {"device_id": d["id"], "user_name": d["user_name"]}
                    for d in w.devices
                ],
            }
            for w in plan.waves
        ],
    }


# =====================================================================
# Global Settings, Password Change, Backup & Event Logs
# =====================================================================

@router.get("/settings")
async def admin_get_settings(
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Returns public global settings alongside the resolved central base URL."""
    settings_dict = await db.get_public_settings()
    settings_dict["effective_central_url"] = await coordinator.get_effective_base_url()
    return settings_dict


@router.put("/settings")
async def admin_update_settings(
    req: SystemSettingsUpdateRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Updates global coordinator settings (open policy, lease TTL, NTFY URL, public URL override)."""
    await db.set_setting("open_policy", req.open_policy)
    await db.set_setting("lease_ttl_sec", str(req.lease_ttl_sec))
    await db.set_setting("ntfy_broker_url", req.ntfy_broker_url.strip().rstrip("/"))
    await db.set_setting("central_public_url", req.central_public_url.strip().rstrip("/"))
    out = await db.get_public_settings()
    out["effective_central_url"] = await coordinator.get_effective_base_url()
    return out


@router.post("/settings/password")
async def admin_change_password(
    req: AdminPasswordChangeRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Changes the administrator password after validating the current password and confirmation."""
    if req.confirm_password is not None and req.confirm_password != req.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nowe hasło i jego potwierdzenie nie są identyczne",
        )
    stored_hash = await db.get_setting("admin_password_hash")
    if not verify_password(req.current_password, stored_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Aktualne hasło jest nieprawidłowe",
        )
    await db.set_setting("admin_password_hash", hash_password(req.new_password))
    await db.log_event("ADMIN_PASSWORD_CHANGED", actor_name="Admin")
    return {"status": "ok"}


@router.get("/backup/export")
async def admin_export_backup(
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Exports full system topology (gates, buttons, groups, schedules, settings) as JSON."""
    return await db.export_backup()


@router.post("/backup/import")
async def admin_import_backup(
    req: BackupImportRequest,
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> Dict[str, Any]:
    """Imports a JSON configuration backup exported from DoorbellCentral."""
    await db.import_backup(req.data)
    await db.log_event("ADMIN_BACKUP_IMPORTED", actor_name="Admin")
    return {"status": "ok"}


@router.get("/logs")
async def admin_list_logs(
    gate_id: Optional[str] = Query(default=None),
    event_type: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _admin: bool = Depends(require_admin),
    db: Database = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Queries persistent audit event logs with optional gate and event-type filters."""
    return await db.list_event_logs(gate_id=gate_id, event_type=event_type, limit=limit)
