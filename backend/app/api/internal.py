"""Internal LAN endpoints for gate hardware agents (gate_client) and LiveKit webhooks."""

import logging
from typing import Any, Dict, Optional

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)

from app.api.deps import (
    get_coordinator,
    get_db,
    get_gate_hub,
    get_livekit,
    verify_gate_header,
)
from app.db import Database
from app.fsm import CallCoordinator
from app.gate_hub import GateConnectionHub
from app.models import GateMailboxReport
from app.webrtc import LiveKitService, LiveKitWebhookError

logger = logging.getLogger("central.api.internal")

router = APIRouter(prefix="/internal", tags=["internal"])


@router.websocket("/gates/{gate_id}/ws")
async def gate_control_websocket(
    websocket: WebSocket,
    gate_id: str,
) -> None:
    """Persistent control WebSocket maintained by each gate SBC."""
    db: Database = websocket.app.state.db
    gate_hub: GateConnectionHub = websocket.app.state.gate_hub
    coordinator: CallCoordinator = websocket.app.state.coordinator

    secret = websocket.headers.get("x-gate-secret") or websocket.query_params.get("secret")
    if not secret:
        await websocket.close(code=4401, reason="Missing gate secret")
        return

    gate = await db.verify_gate_secret(gate_id, secret.strip())
    if not gate:
        await websocket.close(code=4403, reason="Invalid gate secret or disabled gate")
        return

    await websocket.accept()
    await gate_hub.register(gate_id, websocket)
    await db.log_event("GATE_CONNECTED", gate_id=gate_id)

    try:
        while True:
            msg: Dict[str, Any] = await websocket.receive_json()
            msg_type = msg.get("type")

            if msg_type == "hello":
                caps = msg.get("capabilities") if isinstance(msg.get("capabilities"), dict) else {}
                await gate_hub.touch(gate_id, capabilities=caps)
                if isinstance(msg.get("mailbox_has_mail"), bool):
                    await coordinator.handle_mailbox_update(gate_id, msg["mailbox_has_mail"])
                await websocket.send_json({"cmd": "hello_ack", "gate_id": gate_id})

            elif msg_type == "ping":
                await gate_hub.touch(gate_id)
                await websocket.send_json({"cmd": "pong"})

            elif msg_type == "mailbox":
                if isinstance(msg.get("has_mail"), bool):
                    await coordinator.handle_mailbox_update(gate_id, msg["has_mail"])

            else:
                await gate_hub.touch(gate_id)
    except WebSocketDisconnect:
        pass
    except Exception as err:
        logger.warning("WebSocket error on gate '%s': %s", gate_id, err)
    finally:
        await gate_hub.unregister(gate_id, websocket)
        await db.log_event("GATE_DISCONNECTED", gate_id=gate_id)


async def _extract_ring_request_data(
    request: Request,
    query_label: Optional[str] = None,
) -> tuple[Optional[bytes], Optional[str], Optional[str]]:
    """Extracts optional JPEG snapshot, target button_id, and human label from a gate ring request."""
    snapshot_bytes: Optional[bytes] = None
    form_target: Optional[str] = None
    form_label: Optional[str] = query_label
    content_type = (request.headers.get("content-type") or "").lower()

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("snapshot")
        if upload is not None and hasattr(upload, "read"):
            raw = await upload.read()  # type: ignore[misc]
            if raw:
                snapshot_bytes = bytes(raw)
        if isinstance(form.get("target"), str):
            form_target = str(form.get("target")).strip() or None
        if not form_label and isinstance(form.get("label"), str):
            form_label = str(form.get("label")).strip() or None
    elif "image/jpeg" in content_type:
        raw_body = await request.body()
        if raw_body:
            snapshot_bytes = raw_body
    elif "application/json" in content_type:
        body = await request.json()
        if isinstance(body, dict):
            if isinstance(body.get("target"), str):
                form_target = body["target"].strip() or None
            if not form_label and isinstance(body.get("label"), str):
                form_label = body["label"].strip() or None

    return snapshot_bytes, form_target, form_label


@router.post("/gates/{gate_id}/ring")
async def gate_ring(
    gate_id: str,
    request: Request,
    target: Optional[str] = None,
    label: Optional[str] = None,
    _gate: Dict[str, Any] = Depends(verify_gate_header),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """
    Triggered when the general physical doorbell button (or serial 'all' code) is pressed at `gate_id`.
    Also accepts optional `target` & `label` via query/form/JSON.
    """
    snapshot_bytes, form_target, eff_label = await _extract_ring_request_data(request, label)
    return await coordinator.trigger_ring(
        gate_id,
        snapshot_bytes=snapshot_bytes,
        button_id=target or form_target,
        button_label=eff_label,
    )


@router.post("/gates/{gate_id}/ring/{target_id}")
async def gate_ring_targeted(
    gate_id: str,
    target_id: str,
    request: Request,
    label: Optional[str] = None,
    _gate: Dict[str, Any] = Depends(verify_gate_header),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """
    Dedicated multi-button endpoint triggered when a serial port button code is pressed at `gate_id`:
      - `/internal/gates/{gate_id}/ring/all` -> general ring to all configured schedule recipients
      - `/internal/gates/{gate_id}/ring/{target_id}` -> targeted ring (e.g. `pietro_1`, `pietro_2`)
    """
    snapshot_bytes, _, eff_label = await _extract_ring_request_data(request, label)
    return await coordinator.trigger_ring(
        gate_id,
        snapshot_bytes=snapshot_bytes,
        button_id=target_id,
        button_label=eff_label,
    )


@router.post("/gates/{gate_id}/mailbox")
async def gate_mailbox_report(
    gate_id: str,
    report: GateMailboxReport,
    _gate: Dict[str, Any] = Depends(verify_gate_header),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Updates mailbox state (full or emptied) reported by `mailbox_monitor` on `gate_id`."""
    return await coordinator.handle_mailbox_update(gate_id, report.has_mail)


@router.post("/gates/{gate_id}/ping")
async def gate_http_ping(
    gate_id: str,
    gate: Dict[str, Any] = Depends(verify_gate_header),
    gate_hub: GateConnectionHub = Depends(get_gate_hub),
) -> Dict[str, Any]:
    """Diagnostic health check used by `gate-ctl doctor` over SSH."""
    return {
        "status": "ok",
        "gate_id": gate_id,
        "display_name": gate["display_name"],
        "ws_connected": gate_hub.is_online(gate_id),
    }


@router.post("/gates/{gate_id}/test-webrtc")
async def gate_test_webrtc_token(
    gate_id: str,
    gate: Dict[str, Any] = Depends(verify_gate_header),
    livekit: LiveKitService = Depends(get_livekit),
) -> Dict[str, Any]:
    """Issues a short-lived diagnostic LiveKit room token for `gate-ctl test webrtc`."""
    room_name = f"diag_{gate_id}"
    token = livekit.create_participant_token(
        room_name=room_name,
        identity=f"gate_diag:{gate_id}",
        display_name=f"Diag {gate['display_name']}",
        ttl_sec=120,
    )
    return {
        "livekit_url": livekit.ws_url,
        "livekit_token": token,
        "room_name": room_name,
    }


@router.post("/livekit/webhook")
async def livekit_webhook(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    livekit: LiveKitService = Depends(get_livekit),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, str]:
    """Receives signed room/participant lifecycle events from the self-hosted LiveKit SFU."""
    raw_body = await request.body()
    try:
        event = livekit.verify_webhook(raw_body, authorization or "")
    except LiveKitWebhookError as err:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(err)) from err

    event_name = event.get("event")
    room = event.get("room") or {}
    participant = event.get("participant") or {}
    room_name = room.get("name")
    identity = participant.get("identity")

    if event_name == "participant_left" and room_name and identity:
        await coordinator.handle_livekit_participant_left(room_name, identity)

    return {"status": "ok"}
