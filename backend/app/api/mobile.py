"""REST API endpoints consumed by the Android Doorbell app."""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status

from app.api.deps import get_coordinator, get_db, get_gate_hub, require_device
from app.db import Database
from app.fsm import CallCoordinator
from app.gate_hub import GateConnectionHub
from app.models import (
    ActiveCallSummary,
    ClaimCallResponse,
    DeviceProfileResponse,
    DeviceRegisterRequest,
    DeviceRegisterResponse,
    GateStatusItem,
    OpenCallRequest,
    OpenCallResponse,
    OwnerTokenRequest,
    TransferCallRequest,
    TransferDirectoryResponse,
    TransferTargetDevice,
    TransferTargetGroup,
    UpdateEndpointRequest,
)

router = APIRouter(prefix="/api", tags=["mobile"])


def _to_profile_response(device: Dict[str, Any]) -> DeviceProfileResponse:
    """Maps an internal device record with permissions to its mobile API response model."""
    return DeviceProfileResponse(
        device_id=device["device_id"],
        user_name=device["user_name"],
        up_endpoint=device["up_endpoint"],
        enabled=device["enabled"],
        groups=device["groups"],
        accessible_gate_ids=device["accessible_gate_ids"],
        open_without_ring_gate_ids=device["open_without_ring_gate_ids"],
    )


@router.post("/devices/register", response_model=DeviceRegisterResponse)
async def register_device(
    req: DeviceRegisterRequest,
    db: Database = Depends(get_db),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> DeviceRegisterResponse:
    """Pairs an Android phone using a one-time pairing code and stores its UnifiedPush endpoint."""
    result = await db.register_device_with_pairing_code(
        req.pairing_code,
        req.up_endpoint,
        user_name_override=req.user_name,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kod parowania jest nieprawidłowy, wygasł lub został już użyty",
        )

    device, raw_auth_token = result
    await db.log_event(
        "DEVICE_PAIRED",
        actor_device_id=device["device_id"],
        actor_name=device["user_name"],
    )
    return DeviceRegisterResponse(
        device_id=device["device_id"],
        auth_token=raw_auth_token,
        user_name=device["user_name"],
        central_base_url=await coordinator.get_effective_base_url(),
        profile=_to_profile_response(device),
    )


@router.get("/devices/me", response_model=DeviceProfileResponse)
async def get_my_device_profile(
    device: Dict[str, Any] = Depends(require_device),
) -> DeviceProfileResponse:
    """Returns the authenticated device profile, groups, and accessible gate IDs."""
    return _to_profile_response(device)


@router.put("/devices/me/endpoint")
async def update_my_endpoint(
    req: UpdateEndpointRequest,
    device: Dict[str, Any] = Depends(require_device),
    db: Database = Depends(get_db),
) -> Dict[str, str]:
    """Updates the device's UnifiedPush endpoint when refreshed by the NTFY distributor."""
    await db.update_device_endpoint(device["device_id"], req.up_endpoint)
    return {"status": "ok"}


@router.get("/devices", response_model=TransferDirectoryResponse)
async def list_transfer_directory(
    gate_id: Optional[str] = Query(default=None),
    device: Dict[str, Any] = Depends(require_device),
    db: Database = Depends(get_db),
) -> TransferDirectoryResponse:
    """Returns active peers and groups available as transfer targets (filtered by gate access)."""
    if gate_id and gate_id not in device["accessible_gate_ids"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Device has no access to this gate",
        )

    all_devices = await db.list_devices()
    all_groups = await db.list_groups()

    target_devices: List[TransferTargetDevice] = []
    for d in all_devices:
        if not d["enabled"] or d["device_id"] == device["device_id"]:
            continue
        if gate_id and gate_id not in d["accessible_gate_ids"]:
            continue
        target_devices.append(
            TransferTargetDevice(
                device_id=d["device_id"],
                user_name=d["user_name"],
                gate_ids=d["accessible_gate_ids"],
            )
        )

    target_groups: List[TransferTargetGroup] = []
    for g in all_groups:
        if gate_id and gate_id not in g["gate_ids"]:
            continue
        target_groups.append(
            TransferTargetGroup(
                group_id=g["id"],
                name=g["name"],
                gate_ids=g["gate_ids"],
            )
        )

    return TransferDirectoryResponse(devices=target_devices, groups=target_groups)


@router.get("/gates/status", response_model=List[GateStatusItem])
async def list_accessible_gates_status(
    device: Dict[str, Any] = Depends(require_device),
    db: Database = Depends(get_db),
    gate_hub: GateConnectionHub = Depends(get_gate_hub),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> List[GateStatusItem]:
    """
    Returns status ONLY for gates assigned to the device's groups (`group_gates`),
    including mailbox mail status for HomeScreen display.
    """
    accessible = set(device["accessible_gate_ids"])
    open_anytime = set(device["open_without_ring_gate_ids"])
    gates = await db.list_gates(only_enabled=True)

    items: List[GateStatusItem] = []
    for g in gates:
        gid = g["id"]
        if gid not in accessible:
            continue
        active = coordinator.get_active_session(gid)
        active_summary = (
            ActiveCallSummary(
                call_id=active.call_id,
                state=active.state,  # type: ignore[arg-type]
                owner_device_id=active.owner_device_id,
                owner_name=active.owner_name,
                started_at=active.started_at,
                button_id=active.button_id,
                target_name=active.target_name,
                is_recipient=(
                    not active.enforce_recipient_filter
                    or device["device_id"] in active.allowed_ring_device_ids
                    or active.owner_device_id == device["device_id"]
                    or device["device_id"] in active.transfer_target_device_ids
                ),
            )
            if active
            else None
        )
        items.append(
            GateStatusItem(
                gate_id=gid,
                display_name=g["display_name"],
                online=gate_hub.is_online(gid),
                last_seen_at=gate_hub.get_last_seen(gid),
                mailbox_enabled=g["mailbox_enabled"],
                mailbox_has_mail=g["mailbox_has_mail"],
                mailbox_updated_at=g["mailbox_updated_at"],
                can_open_without_ring=(gid in open_anytime),
                active_call=active_summary,
            )
        )
    return items


@router.get("/calls/{call_id}/snapshot")
async def get_call_snapshot(
    call_id: str,
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Response:
    """Serves the cached JPEG visitor snapshot captured when `call_id` started ringing."""
    gate_id = coordinator.get_call_gate_id(call_id)
    if gate_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")
    if gate_id not in device["accessible_gate_ids"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Device has no access to this gate",
        )
    jpeg = coordinator.get_snapshot(call_id)
    if not jpeg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not available")
    return Response(content=jpeg, media_type="image/jpeg")


@router.post("/calls/{call_id}/claim", response_model=ClaimCallResponse)
async def claim_call(
    call_id: str,
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Atomically claims an active ringing/transferring call and returns LiveKit credentials."""
    return await coordinator.claim_call(call_id, device)


@router.post("/calls/{call_id}/open", response_model=OpenCallResponse)
async def open_call_gate(
    call_id: str,
    body: Optional[OpenCallRequest] = Body(default=None),
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Triggers gate unlock either directly from a notification (RINGING) or during an owned call."""
    owner_token = body.owner_token if body else None
    return await coordinator.open_call_gate(call_id, device, owner_token=owner_token)


@router.post("/calls/{call_id}/transfer")
async def transfer_call(
    call_id: str,
    req: TransferCallRequest,
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Transfers an active owned call to another household device or user group."""
    return await coordinator.transfer_call(
        call_id,
        device,
        owner_token=req.owner_token,
        target_device_id=req.target_device_id,
        target_group_id=req.target_group_id,
    )


@router.post("/calls/{call_id}/hangup")
async def hangup_call(
    call_id: str,
    req: OwnerTokenRequest,
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Ends the active call or preview session owned by the calling device."""
    return await coordinator.hangup(call_id, device, req.owner_token)


@router.post("/calls/{call_id}/heartbeat")
async def heartbeat_call(
    call_id: str,
    req: OwnerTokenRequest,
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Renews the call ownership lease so the watchdog keeps the WebRTC session alive."""
    return await coordinator.heartbeat(call_id, device, req.owner_token)


@router.post("/gates/{gate_id}/preview", response_model=ClaimCallResponse)
async def preview_gate(
    gate_id: str,
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Starts live WebRTC preview for any device with access to `gate_id`."""
    return await coordinator.start_preview(gate_id, device)


@router.post("/gates/{gate_id}/unlock")
async def direct_unlock_gate(
    gate_id: str,
    device: Dict[str, Any] = Depends(require_device),
    coordinator: CallCoordinator = Depends(get_coordinator),
) -> Dict[str, Any]:
    """Unlocks a gate directly from the mobile app without an active doorbell ring."""
    return await coordinator.direct_unlock_gate(gate_id, device)
