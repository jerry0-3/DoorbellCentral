"""Per-gate Finite State Machine (FSM), Lease Watchdog, and Call Coordinator."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
import hmac
import logging
import time
from typing import Any, Dict, List, Optional, Set
import uuid

from fastapi import HTTPException, status

from app.config import Settings
from app.db import Database, utc_now_iso
from app.gate_hub import GateConnectionHub
from app.push import UnifiedPushDispatcher
from app.routing import PlannedWave, resolve_routing_plan
from app.security import generate_secret_token
from app.webrtc import LiveKitService

logger = logging.getLogger("central.fsm")

MAX_HISTORY_CALLS = 500
MAX_CACHED_SNAPSHOTS = 30


@dataclass
class CallSession:
    """In-memory state container for an active call or live preview on a single gate."""

    call_id: str
    gate_id: str
    gate_name: str
    state: str  # RINGING | CLAIMED | TRANSFERRING | PREVIEW
    room_name: str
    notification_channel: str
    button_id: Optional[str] = None
    target_name: Optional[str] = None
    allowed_ring_device_ids: Set[str] = field(default_factory=set)
    enforce_recipient_filter: bool = False
    started_at: str = field(default_factory=utc_now_iso)
    owner_device_id: Optional[str] = None
    owner_name: Optional[str] = None
    owner_endpoint: Optional[str] = None
    owner_token: Optional[str] = None
    lease_expires_at: float = 0.0

    # Śledzenie powiadomionych urządzeń (device_id -> up_endpoint) do wygaszania powiadomień
    notified_devices: Dict[str, str] = field(default_factory=dict)

    # Stan przekazania (TRANSFERRING)
    transfer_target_device_ids: Set[str] = field(default_factory=set)
    previous_owner_device_id: Optional[str] = None
    previous_owner_name: Optional[str] = None
    previous_owner_endpoint: Optional[str] = None
    transfer_fallback_used: bool = False

    # Zadania asynchroniczne przypisane do sesji
    escalation_task: Optional[asyncio.Task[None]] = None
    timeout_task: Optional[asyncio.Task[None]] = None
    auto_hangup_task: Optional[asyncio.Task[None]] = None

    def cancel_tasks(self) -> None:
        """Cancels all active async timers except the currently executing task."""
        current = asyncio.current_task()
        for t in (self.escalation_task, self.timeout_task, self.auto_hangup_task):
            if t is not None and not t.done() and t is not current:
                t.cancel()
        self.escalation_task = None
        self.timeout_task = None
        self.auto_hangup_task = None


class CallCoordinator:
    """
    Central coordinator maintaining an independent FSM + mutex (`asyncio.Lock`) per `gate_id`.
    Guarantees zero race conditions across concurrent mobile actions and parallel gate calls.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        gate_hub: GateConnectionHub,
        push: UnifiedPushDispatcher,
        livekit: LiveKitService,
    ) -> None:
        self.settings = settings
        self.db = db
        self.gate_hub = gate_hub
        self.push = push
        self.livekit = livekit

        self._gate_locks: Dict[str, asyncio.Lock] = {}
        self._active_sessions: Dict[str, CallSession] = {}
        self._call_to_gate: "OrderedDict[str, str]" = OrderedDict()
        self._ended_calls: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._snapshots: "OrderedDict[str, bytes]" = OrderedDict()
        self._watchdog_task: Optional[asyncio.Task[None]] = None

    def _get_lock(self, gate_id: str) -> asyncio.Lock:
        """Returns (creating lazily) the per-gate asyncio mutex protecting FSM transitions."""
        lock = self._gate_locks.get(gate_id)
        if lock is None:
            lock = asyncio.Lock()
            self._gate_locks[gate_id] = lock
        return lock

    async def start(self) -> None:
        """Starts the background lease-watchdog task that reaps stalled sessions."""
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(
                self._watchdog_loop(), name="CallLeaseWatchdog"
            )

    async def stop(self) -> None:
        """Stops the lease watchdog and cancels all running session background tasks."""
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass
            self._watchdog_task = None

        for session in list(self._active_sessions.values()):
            session.cancel_tasks()
        self._active_sessions.clear()

    async def get_effective_base_url(self) -> str:
        """Returns the public LAN base URL from DB settings override or environment config."""
        override = (await self.db.get_setting("central_public_url", "")).strip()
        if override:
            return override.rstrip("/")
        return self.settings.effective_base_url

    def get_active_session(self, gate_id: str) -> Optional[CallSession]:
        """Returns the active `CallSession` for `gate_id`, or `None` if idle."""
        return self._active_sessions.get(gate_id)

    def get_snapshot(self, call_id: str) -> Optional[bytes]:
        """Retrieves cached JPEG snapshot bytes associated with `call_id`."""
        return self._snapshots.get(call_id)

    def get_call_gate_id(self, call_id: str) -> Optional[str]:
        """Maps a current or recently ended `call_id` back to its `gate_id`."""
        return self._call_to_gate.get(call_id)

    def _remember_call_gate(self, call_id: str, gate_id: str) -> None:
        """Records `call_id -> gate_id` in a bounded LRU cache for replay/410 checks."""
        self._call_to_gate[call_id] = gate_id
        self._call_to_gate.move_to_end(call_id)
        while len(self._call_to_gate) > MAX_HISTORY_CALLS:
            self._call_to_gate.popitem(last=False)

    def _store_snapshot(self, call_id: str, jpeg_bytes: bytes) -> None:
        """Stores a doorbell camera snapshot in a bounded in-memory LRU cache."""
        self._snapshots[call_id] = jpeg_bytes
        self._snapshots.move_to_end(call_id)
        while len(self._snapshots) > MAX_CACHED_SNAPSHOTS:
            self._snapshots.popitem(last=False)

    def _record_ended_call(self, session: CallSession, reason: str, actor_name: Optional[str]) -> None:
        """Caches call-end metadata so late mobile actions receive an informative 410 Gone."""
        self._ended_calls[session.call_id] = {
            "gate_id": session.gate_id,
            "ended_at": utc_now_iso(),
            "reason": reason,
            "by": actor_name,
        }
        self._ended_calls.move_to_end(session.call_id)
        while len(self._ended_calls) > MAX_HISTORY_CALLS:
            self._ended_calls.popitem(last=False)

    # =====================================================================
    # 1. Doorbell Ring & Escalation
    # =====================================================================

    async def trigger_ring(
        self,
        gate_id: str,
        snapshot_bytes: Optional[bytes] = None,
        button_id: Optional[str] = None,
        button_label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Handles a physical doorbell press on `gate_id`.
        `button_id=None` (or `'all'`) triggers a general ring; any other `button_id`
        triggers a targeted multi-button ring (e.g. 'pietro_1').
        """
        gate = await self.db.get_gate(gate_id)
        if not gate or not gate["enabled"]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown or disabled gate")

        norm_btn = (button_id or "").strip() or None
        if norm_btn == "all":
            norm_btn = None

        if norm_btn is not None:
            existing_btn = await self.db.get_gate_button(gate_id, norm_btn)
            if existing_btn is None:
                # Automatyczna rejestracja nowego przycisku z bramy, aby od razu pojawił się w Panelu Admina
                await self.db.upsert_gate_button(
                    gate_id=gate_id,
                    button_id=norm_btn,
                    display_name=(button_label or "").strip() or norm_btn,
                    serial_code_hint="",
                    group_ids=[],
                )

        lock = self._get_lock(gate_id)
        wave0_endpoints: List[str] = []
        ring_payload: Dict[str, Any] = {}

        async with lock:
            existing = self._active_sessions.get(gate_id)
            if existing is not None:
                if existing.state == "PREVIEW":
                    # Prawdziwy gość przy bramie ma pierwszeństwo przed podglądem
                    await self._terminate_session_locked(
                        existing,
                        reason="preempted_by_ring",
                        actor_name=None,
                        leave_gate_call=True,
                    )
                else:
                    # Trwa już dzwonienie lub rozmowa — nie rozrywamy sesji przy ponownym wciśnięciu
                    if snapshot_bytes:
                        self._store_snapshot(existing.call_id, snapshot_bytes)
                    return {
                        "call_id": existing.call_id,
                        "gate_id": gate_id,
                        "button_id": existing.button_id,
                        "state": existing.state,
                        "deduplicated": True,
                    }

            plan = await resolve_routing_plan(
                self.db,
                gate_id,
                button_id=norm_btn,
                button_label=button_label,
            )
            call_id = str(uuid.uuid4())
            room_name = f"call_{gate_id}_{call_id[:8]}"
            if snapshot_bytes:
                self._store_snapshot(call_id, snapshot_bytes)

            display_title = (
                f"{gate['display_name']} — {plan.target_display_name}"
                if plan.target_display_name
                else gate["display_name"]
            )
            planned_ids = {d["id"] for w in plan.waves for d in w.devices}
            enforce_filter = (norm_btn is not None) or (len(planned_ids) > 0)

            session = CallSession(
                call_id=call_id,
                gate_id=gate_id,
                gate_name=display_title,
                state="RINGING",
                room_name=room_name,
                notification_channel=plan.notification_channel,
                button_id=norm_btn,
                target_name=plan.target_display_name,
                allowed_ring_device_ids=planned_ids,
                enforce_recipient_filter=enforce_filter,
            )
            self._active_sessions[gate_id] = session
            self._remember_call_gate(call_id, gate_id)

            base_url = await self.get_effective_base_url()
            snapshot_url = f"{base_url}/api/calls/{call_id}/snapshot" if snapshot_bytes else None
            ring_payload = {
                "event": "RING",
                "call_id": call_id,
                "gate_id": gate_id,
                "gate_name": display_title,
                "button_id": norm_btn,
                "target_name": plan.target_display_name,
                "channel": plan.notification_channel,
                "snapshot_url": snapshot_url,
                "timestamp": session.started_at,
            }

            immediate_waves = [w for w in plan.waves if w.delay_sec <= 0]
            delayed_waves = [w for w in plan.waves if w.delay_sec > 0]

            for wave in immediate_waves:
                for dev in wave.devices:
                    if dev["id"] not in session.notified_devices:
                        session.notified_devices[dev["id"]] = dev["up_endpoint"]
                        wave0_endpoints.append(dev["up_endpoint"])

            if delayed_waves:
                session.escalation_task = asyncio.create_task(
                    self._run_escalation(gate_id, call_id, delayed_waves, ring_payload),
                    name=f"Escalation-{gate_id}-{call_id[:8]}",
                )

            session.timeout_task = asyncio.create_task(
                self._run_ring_timeout(gate_id, call_id, float(gate["ring_timeout_sec"])),
                name=f"RingTimeout-{gate_id}-{call_id[:8]}",
            )

            await self.db.log_event(
                "RING",
                gate_id=gate_id,
                call_id=call_id,
                details={
                    "button_id": norm_btn or "all",
                    "target_name": plan.target_display_name,
                    "rule": plan.matched_rule_name,
                    "holiday": plan.holiday_name,
                    "channel": plan.notification_channel,
                    "has_snapshot": bool(snapshot_bytes),
                    "wave0_devices": len(wave0_endpoints),
                },
            )

        if wave0_endpoints:
            await self.push.broadcast(wave0_endpoints, ring_payload)

        return {
            "call_id": call_id,
            "gate_id": gate_id,
            "button_id": norm_btn,
            "target_name": plan.target_display_name,
            "state": "RINGING",
            "deduplicated": False,
        }

    async def _run_escalation(
        self,
        gate_id: str,
        call_id: str,
        delayed_waves: List[PlannedWave],
        base_payload: Dict[str, Any],
    ) -> None:
        """Dispatches delayed routing waves sequentially while the session stays in RINGING."""
        start_mono = time.monotonic()
        try:
            for wave in delayed_waves:
                elapsed = time.monotonic() - start_mono
                wait_sec = max(0.0, float(wave.delay_sec) - elapsed)
                if wait_sec > 0:
                    await asyncio.sleep(wait_sec)

                endpoints_to_ring: List[str] = []
                async with self._get_lock(gate_id):
                    session = self._active_sessions.get(gate_id)
                    if session is None or session.call_id != call_id or session.state != "RINGING":
                        return
                    for dev in wave.devices:
                        if dev["id"] not in session.notified_devices:
                            session.notified_devices[dev["id"]] = dev["up_endpoint"]
                            endpoints_to_ring.append(dev["up_endpoint"])

                if endpoints_to_ring:
                    logger.info(
                        "Escalating call %s on gate '%s' to group '%s' (%d devices)",
                        call_id,
                        gate_id,
                        wave.group_name,
                        len(endpoints_to_ring),
                    )
                    await self.push.broadcast(endpoints_to_ring, base_payload)
        except asyncio.CancelledError:
            return

    async def _run_ring_timeout(self, gate_id: str, call_id: str, timeout_sec: float) -> None:
        """Marks an unanswered call as MISSED after `timeout_sec` and dismisses notifications."""
        try:
            await asyncio.sleep(timeout_sec)
            async with self._get_lock(gate_id):
                session = self._active_sessions.get(gate_id)
                if session is None or session.call_id != call_id or session.state != "RINGING":
                    return
                logger.info("Ring timeout expired for call %s on gate '%s'.", call_id, gate_id)
                await self._terminate_session_locked(
                    session,
                    reason="missed",
                    actor_name=None,
                    leave_gate_call=False,
                    notify_ring_ended_on_gate=True,
                    log_event_type="MISSED",
                )
        except asyncio.CancelledError:
            return

    # =====================================================================
    # 2. Claim Call (Atomic Ownership + LiveKit Session)
    # =====================================================================

    async def claim_call(self, call_id: str, device: Dict[str, Any]) -> Dict[str, Any]:
        """Atomically claims an active RINGING/TRANSFERRING call, issuing LiveKit tokens and an owner lease."""
        gate_id = self._require_call_and_access(call_id, device)
        gate = await self.db.get_gate(gate_id)
        if not gate:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Gate not found")

        lease_ttl = int(await self.db.get_setting("lease_ttl_sec", "15"))
        other_endpoints: List[str] = []
        join_gate_cmd: Optional[Dict[str, Any]] = None

        async with self._get_lock(gate_id):
            session = self._active_sessions.get(gate_id)
            if session is None or session.call_id != call_id:
                if call_id in self._ended_calls:
                    raise HTTPException(
                        status_code=status.HTTP_410_GONE,
                        detail={"error": "call_ended", "info": self._ended_calls[call_id]},
                    )
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")

            if session.state in ("CLAIMED", "PREVIEW"):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error": "already_claimed",
                        "claimed_by": session.owner_name,
                        "message": f"{session.owner_name} już rozmawia",
                    },
                )

            if session.state == "TRANSFERRING":
                if (
                    session.transfer_target_device_ids
                    and device["device_id"] not in session.transfer_target_device_ids
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "error": "not_transfer_target",
                            "message": "Połączenie jest przekazywane do innego domownika",
                        },
                    )

            if session.state == "RINGING" and session.enforce_recipient_filter:
                if device["device_id"] not in session.allowed_ring_device_ids:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="To połączenie jest skierowane do innej grupy odbiorców",
                    )

            was_ringing = session.state == "RINGING"
            session.cancel_tasks()
            session.state = "CLAIMED"
            session.owner_device_id = device["device_id"]
            session.owner_name = device["user_name"]
            session.owner_endpoint = device["up_endpoint"]
            session.owner_token = generate_secret_token(24)
            session.lease_expires_at = time.monotonic() + float(lease_ttl)
            session.transfer_target_device_ids.clear()

            other_endpoints = [
                ep
                for dev_id, ep in session.notified_devices.items()
                if dev_id != device["device_id"]
            ]
            # Po wygaszeniu czyścimy listę dzwoniących, zostawiając tylko aktualnego właściciela
            session.notified_devices = {device["device_id"]: device["up_endpoint"]}

            token_ttl = max(300, lease_ttl * 20)
            device_lk_token = self.livekit.create_participant_token(
                room_name=session.room_name,
                identity=f"device:{device['device_id']}",
                display_name=device["user_name"],
                ttl_sec=token_ttl,
            )

            if was_ringing:
                gate_lk_token = self.livekit.create_participant_token(
                    room_name=session.room_name,
                    identity=f"gate:{gate_id}",
                    display_name=gate["display_name"],
                    ttl_sec=token_ttl,
                )
                join_gate_cmd = {
                    "cmd": "join_call",
                    "call_id": call_id,
                    "livekit_url": self.livekit.ws_url,
                    "livekit_token": gate_lk_token,
                    "room_name": session.room_name,
                }

            await self.db.log_event(
                "CLAIMED",
                gate_id=gate_id,
                call_id=call_id,
                actor_device_id=device["device_id"],
                actor_name=device["user_name"],
            )

            response_data = {
                "call_id": call_id,
                "gate_id": gate_id,
                "gate_name": session.gate_name,
                "state": "CLAIMED",
                "owner_token": session.owner_token,
                "lease_ttl_sec": lease_ttl,
                "livekit_url": self.livekit.ws_url,
                "livekit_token": device_lk_token,
                "room_name": session.room_name,
            }

        if join_gate_cmd is not None:
            await self.gate_hub.send_command(gate_id, {"cmd": "ring_ended", "call_id": call_id})
            await self.gate_hub.send_command(gate_id, join_gate_cmd)

        if other_endpoints:
            await self.push.broadcast(
                other_endpoints,
                {
                    "event": "CLAIMED",
                    "call_id": call_id,
                    "gate_id": gate_id,
                    "gate_name": gate["display_name"],
                    "by": device["user_name"],
                },
            )

        return response_data

    # =====================================================================
    # 3. Open Gate (from Notification OR during Active Call)
    # =====================================================================

    async def open_call_gate(
        self,
        call_id: str,
        device: Dict[str, Any],
        owner_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Unlocks the gate from either a RINGING notification or an active CLAIMED/PREVIEW session."""
        gate_id = self._require_call_and_access(call_id, device)
        gate = await self.db.get_gate(gate_id)
        if not gate:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Gate not found")

        open_policy = await self.db.get_setting("open_policy", "strict")
        auto_hangup_delay: Optional[float] = None
        notify_owner_loose: Optional[str] = None

        async with self._get_lock(gate_id):
            session = self._active_sessions.get(gate_id)
            if session is None or session.call_id != call_id:
                if call_id in self._ended_calls:
                    raise HTTPException(
                        status_code=status.HTTP_410_GONE,
                        detail={"error": "call_ended", "info": self._ended_calls[call_id]},
                    )
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")

            # SCENARIUSZ A: Stan RINGING (otwarcie bezpośrednio z powiadomienia — zero WebRTC!)
            if session.state == "RINGING":
                if (
                    session.enforce_recipient_filter
                    and device["device_id"] not in session.allowed_ring_device_ids
                ):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="To połączenie jest skierowane do innej grupy odbiorców",
                    )
                await self.gate_hub.send_command(
                    gate_id,
                    {"cmd": "unlock", "call_id": call_id, "actor": device["user_name"]},
                )
                await self._terminate_session_locked(
                    session,
                    reason="opened",
                    actor_name=device["user_name"],
                    actor_device_id=device["device_id"],
                    leave_gate_call=False,
                    notify_ring_ended_on_gate=True,
                    log_event_type="OPENED",
                )
                return {
                    "status": "opened",
                    "gate_id": gate_id,
                    "call_id": call_id,
                    "auto_hangup_sec": 0.0,
                }

            # SCENARIUSZ B: Stan CLAIMED lub PREVIEW
            is_owner = bool(
                owner_token
                and session.owner_token
                and hmac.compare_digest(owner_token, session.owner_token)
            )

            if is_owner:
                await self.gate_hub.send_command(
                    gate_id,
                    {"cmd": "unlock", "call_id": call_id, "actor": device["user_name"]},
                )
                await self.db.log_event(
                    "OPENED",
                    gate_id=gate_id,
                    call_id=call_id,
                    actor_device_id=device["device_id"],
                    actor_name=device["user_name"],
                    details={"mode": "owner_in_call"},
                )
                delay = float(gate["auto_hangup_after_open_sec"])
                auto_hangup_delay = delay
                if delay <= 0.0:
                    await self._terminate_session_locked(
                        session,
                        reason="opened",
                        actor_name=device["user_name"],
                        actor_device_id=device["device_id"],
                        leave_gate_call=True,
                        log_event_type="ENDED",
                    )
                else:
                    if session.auto_hangup_task and not session.auto_hangup_task.done():
                        session.auto_hangup_task.cancel()
                    session.auto_hangup_task = asyncio.create_task(
                        self._run_auto_hangup(gate_id, call_id, delay, device["user_name"]),
                        name=f"AutoHangup-{gate_id}-{call_id[:8]}",
                    )
            else:
                # Ktoś inny kliknął "Otwórz" z powiadomienia podczas trwającej rozmowy
                if open_policy != "loose":
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "error": "already_claimed",
                            "claimed_by": session.owner_name,
                            "message": f"{session.owner_name} już rozmawia",
                        },
                    )
                await self.gate_hub.send_command(
                    gate_id,
                    {"cmd": "unlock", "call_id": call_id, "actor": device["user_name"]},
                )
                await self.db.log_event(
                    "OPENED",
                    gate_id=gate_id,
                    call_id=call_id,
                    actor_device_id=device["device_id"],
                    actor_name=device["user_name"],
                    details={"mode": "loose_policy_while_claimed", "owner": session.owner_name},
                )
                notify_owner_loose = session.owner_endpoint

        if notify_owner_loose:
            await self.push.send_one(
                notify_owner_loose,
                {
                    "event": "GATE_OPENED_BY_OTHER",
                    "call_id": call_id,
                    "gate_id": gate_id,
                    "by": device["user_name"],
                },
            )

        return {
            "status": "opened",
            "gate_id": gate_id,
            "call_id": call_id,
            "auto_hangup_sec": auto_hangup_delay,
        }

    async def _run_auto_hangup(
        self, gate_id: str, call_id: str, delay_sec: float, actor_name: str
    ) -> None:
        """Automatically terminates an active call `delay_sec` after the owner unlocks the gate."""
        try:
            await asyncio.sleep(delay_sec)
            async with self._get_lock(gate_id):
                session = self._active_sessions.get(gate_id)
                if session is None or session.call_id != call_id:
                    return
                await self._terminate_session_locked(
                    session,
                    reason="auto_hangup_after_open",
                    actor_name=actor_name,
                    leave_gate_call=True,
                    log_event_type="ENDED",
                )
        except asyncio.CancelledError:
            return

    # =====================================================================
    # 4. Transfer Call
    # =====================================================================

    async def transfer_call(
        self,
        call_id: str,
        device: Dict[str, Any],
        *,
        owner_token: str,
        target_device_id: Optional[str] = None,
        target_group_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Transitions a CLAIMED call to TRANSFERRING and notifies the target device or group."""
        gate_id = self._require_call_and_access(call_id, device)
        gate = await self.db.get_gate(gate_id)
        if not gate:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Gate not found")

        targets: List[Dict[str, Any]] = []
        if target_device_id:
            target_dev = await self.db.get_device_with_permissions(target_device_id)
            if (
                not target_dev
                or not target_dev["enabled"]
                or gate_id not in target_dev["accessible_gate_ids"]
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Target device is unavailable or has no access to this gate",
                )
            targets = [
                {
                    "id": target_dev["device_id"],
                    "user_name": target_dev["user_name"],
                    "up_endpoint": target_dev["up_endpoint"],
                }
            ]
        elif target_group_id is not None:
            group_devs = await self.db.get_devices_for_group_and_gate(target_group_id, gate_id)
            filtered = [d for d in group_devs if d["id"] != device["device_id"]]
            targets = filtered or group_devs
            if not targets:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Target group has no active devices with access to this gate",
                )

        base_url = await self.get_effective_base_url()
        has_snap = call_id in self._snapshots

        async with self._get_lock(gate_id):
            session = self._active_sessions.get(gate_id)
            if session is None or session.call_id != call_id:
                raise HTTPException(status_code=status.HTTP_410_GONE, detail="Call already ended")

            if session.state != "CLAIMED" or not session.owner_token or not hmac.compare_digest(
                owner_token, session.owner_token
            ):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid owner_token")

            session.cancel_tasks()
            session.previous_owner_device_id = device["device_id"]
            session.previous_owner_name = device["user_name"]
            session.previous_owner_endpoint = device["up_endpoint"]
            session.transfer_fallback_used = False

            session.state = "TRANSFERRING"
            session.owner_token = None
            session.owner_device_id = None
            session.owner_name = None
            session.transfer_target_device_ids = {t["id"] for t in targets}
            session.notified_devices = {t["id"]: t["up_endpoint"] for t in targets}

            ring_payload = {
                "event": "RING",
                "call_id": call_id,
                "gate_id": gate_id,
                "gate_name": session.gate_name,
                "channel": session.notification_channel,
                "snapshot_url": f"{base_url}/api/calls/{call_id}/snapshot" if has_snap else None,
                "is_transfer": True,
                "transferred_by": device["user_name"],
                "timestamp": utc_now_iso(),
            }

            session.timeout_task = asyncio.create_task(
                self._run_transfer_timeout(
                    gate_id,
                    call_id,
                    float(gate["transfer_timeout_sec"]),
                    bool(gate["transfer_fallback_to_caller"]),
                ),
                name=f"TransferTimeout-{gate_id}-{call_id[:8]}",
            )

            await self.db.log_event(
                "TRANSFERRED",
                gate_id=gate_id,
                call_id=call_id,
                actor_device_id=device["device_id"],
                actor_name=device["user_name"],
                details={
                    "target_device_id": target_device_id,
                    "target_group_id": target_group_id,
                    "target_count": len(targets),
                },
            )

        await self.gate_hub.send_command(
            gate_id, {"cmd": "play_audio", "sound": "transfer", "call_id": call_id}
        )
        await self.push.broadcast([t["up_endpoint"] for t in targets], ring_payload)

        return {"status": "transferring", "call_id": call_id, "targets": len(targets)}

    async def _run_transfer_timeout(
        self,
        gate_id: str,
        call_id: str,
        timeout_sec: float,
        fallback_to_caller: bool,
    ) -> None:
        """Handles unanswered transfers by optionally ringing back the previous owner or ending the call."""
        try:
            await asyncio.sleep(timeout_sec)
            fallback_endpoint: Optional[str] = None
            fallback_payload: Optional[Dict[str, Any]] = None
            cancel_endpoints: List[str] = []

            async with self._get_lock(gate_id):
                session = self._active_sessions.get(gate_id)
                if session is None or session.call_id != call_id or session.state != "TRANSFERRING":
                    return

                cancel_endpoints = list(session.notified_devices.values())
                if (
                    fallback_to_caller
                    and not session.transfer_fallback_used
                    and session.previous_owner_device_id
                    and session.previous_owner_endpoint
                ):
                    session.transfer_fallback_used = True
                    session.transfer_target_device_ids = {session.previous_owner_device_id}
                    session.notified_devices = {
                        session.previous_owner_device_id: session.previous_owner_endpoint
                    }
                    fallback_endpoint = session.previous_owner_endpoint
                    base_url = await self.get_effective_base_url()
                    fallback_payload = {
                        "event": "RING",
                        "call_id": call_id,
                        "gate_id": gate_id,
                        "gate_name": session.gate_name,
                        "channel": session.notification_channel,
                        "snapshot_url": (
                            f"{base_url}/api/calls/{call_id}/snapshot"
                            if call_id in self._snapshots
                            else None
                        ),
                        "is_transfer_fallback": True,
                        "timestamp": utc_now_iso(),
                    }
                    session.timeout_task = asyncio.create_task(
                        self._run_transfer_timeout(gate_id, call_id, timeout_sec, False),
                        name=f"TransferFallbackTimeout-{gate_id}-{call_id[:8]}",
                    )
                else:
                    await self._terminate_session_locked(
                        session,
                        reason="transfer_timeout",
                        actor_name=None,
                        leave_gate_call=True,
                        log_event_type="ENDED",
                    )
                    return

            if cancel_endpoints:
                await self.push.broadcast(
                    cancel_endpoints,
                    {
                        "event": "ENDED",
                        "call_id": call_id,
                        "gate_id": gate_id,
                        "reason": "transfer_timeout",
                    },
                )
            if fallback_endpoint and fallback_payload:
                await self.push.send_one(fallback_endpoint, fallback_payload)
        except asyncio.CancelledError:
            return

    # =====================================================================
    # 5. Heartbeat, Hangup, On-Demand Preview & Direct Unlock
    # =====================================================================

    async def heartbeat(
        self, call_id: str, device: Dict[str, Any], owner_token: str
    ) -> Dict[str, Any]:
        """Extends the owner's call lease TTL while a LiveKit session is active."""
        gate_id = self._require_call_and_access(call_id, device)
        lease_ttl = int(await self.db.get_setting("lease_ttl_sec", "15"))

        async with self._get_lock(gate_id):
            session = self._active_sessions.get(gate_id)
            if session is None or session.call_id != call_id:
                raise HTTPException(status_code=status.HTTP_410_GONE, detail="Call already ended")

            if (
                session.state not in ("CLAIMED", "PREVIEW")
                or not session.owner_token
                or not hmac.compare_digest(owner_token, session.owner_token)
            ):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid owner_token")

            session.lease_expires_at = time.monotonic() + float(lease_ttl)
            return {"status": "ok", "lease_ttl_sec": lease_ttl, "state": session.state}

    async def hangup(
        self, call_id: str, device: Dict[str, Any], owner_token: str
    ) -> Dict[str, Any]:
        """Gracefully ends an active call or preview session owned by the caller."""
        gate_id = self._require_call_and_access(call_id, device)

        async with self._get_lock(gate_id):
            session = self._active_sessions.get(gate_id)
            if session is None or session.call_id != call_id:
                return {"status": "already_ended"}

            if not session.owner_token or not hmac.compare_digest(owner_token, session.owner_token):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid owner_token")

            await self._terminate_session_locked(
                session,
                reason="hangup",
                actor_name=device["user_name"],
                actor_device_id=device["device_id"],
                leave_gate_call=True,
                log_event_type="ENDED",
            )
            return {"status": "ended"}

    async def start_preview(self, gate_id: str, device: Dict[str, Any]) -> Dict[str, Any]:
        """Starts an on-demand LiveKit video/audio preview for any device with access to `gate_id`."""
        if gate_id not in device["accessible_gate_ids"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Device has no access to this gate",
            )
        gate = await self.db.get_gate(gate_id)
        if not gate or not gate["enabled"]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Gate not found")

        lease_ttl = int(await self.db.get_setting("lease_ttl_sec", "15"))

        async with self._get_lock(gate_id):
            existing = self._active_sessions.get(gate_id)
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error": "gate_busy",
                        "state": existing.state,
                        "claimed_by": existing.owner_name,
                        "message": (
                            f"{existing.owner_name} już korzysta z bramy"
                            if existing.owner_name
                            else "Brama aktualnie dzwoni"
                        ),
                    },
                )

            call_id = str(uuid.uuid4())
            room_name = f"preview_{gate_id}_{call_id[:8]}"
            owner_token = generate_secret_token(24)
            session = CallSession(
                call_id=call_id,
                gate_id=gate_id,
                gate_name=gate["display_name"],
                state="PREVIEW",
                room_name=room_name,
                notification_channel=f"ring_{gate_id}",
                owner_device_id=device["device_id"],
                owner_name=device["user_name"],
                owner_endpoint=device["up_endpoint"],
                owner_token=owner_token,
                lease_expires_at=time.monotonic() + float(lease_ttl),
            )
            self._active_sessions[gate_id] = session
            self._remember_call_gate(call_id, gate_id)

            token_ttl = max(300, lease_ttl * 20)
            device_lk_token = self.livekit.create_participant_token(
                room_name=room_name,
                identity=f"device:{device['device_id']}",
                display_name=device["user_name"],
                ttl_sec=token_ttl,
            )
            gate_lk_token = self.livekit.create_participant_token(
                room_name=room_name,
                identity=f"gate:{gate_id}",
                display_name=gate["display_name"],
                ttl_sec=token_ttl,
            )
            join_cmd = {
                "cmd": "join_call",
                "call_id": call_id,
                "livekit_url": self.livekit.ws_url,
                "livekit_token": gate_lk_token,
                "room_name": room_name,
                "preview": True,
            }

            await self.db.log_event(
                "PREVIEW_STARTED",
                gate_id=gate_id,
                call_id=call_id,
                actor_device_id=device["device_id"],
                actor_name=device["user_name"],
            )

        await self.gate_hub.send_command(gate_id, join_cmd)
        return {
            "call_id": call_id,
            "gate_id": gate_id,
            "gate_name": gate["display_name"],
            "state": "PREVIEW",
            "owner_token": owner_token,
            "lease_ttl_sec": lease_ttl,
            "livekit_url": self.livekit.ws_url,
            "livekit_token": device_lk_token,
            "room_name": room_name,
        }

    async def direct_unlock_gate(self, gate_id: str, device: Dict[str, Any]) -> Dict[str, Any]:
        """Unlocks a gate directly from HomeScreen without an active call (requires `can_open_without_ring`)."""
        if gate_id not in device["accessible_gate_ids"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Device has no access to this gate",
            )
        if gate_id not in device["open_without_ring_gate_ids"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Brak uprawnienia do otwierania tej bramy bez dzwonka",
            )

        sent = await self.gate_hub.send_command(
            gate_id, {"cmd": "unlock", "call_id": None, "actor": device["user_name"]}
        )
        await self.db.log_event(
            "OPENED_DIRECT",
            gate_id=gate_id,
            actor_device_id=device["device_id"],
            actor_name=device["user_name"],
            details={"gate_online": sent},
        )
        return {"status": "opened", "gate_id": gate_id, "gate_online": sent}

    # =====================================================================
    # 6. Mailbox Updates & LiveKit Webhook Handling
    # =====================================================================

    async def handle_mailbox_update(self, gate_id: str, has_mail: bool) -> Dict[str, Any]:
        """Persists mailbox state changes and broadcasts low-priority notifications on state transitions."""
        gate = await self.db.get_gate(gate_id)
        if not gate:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Gate not found")

        prev_state = gate["mailbox_has_mail"]
        updated_gate = await self.db.set_gate_mailbox_state(gate_id, has_mail)
        assert updated_gate is not None

        if gate["mailbox_enabled"] and prev_state != has_mail:
            targets = await self.db.get_mailbox_target_devices(gate_id)
            payload = {
                "event": "MAILBOX_UPDATE",
                "gate_id": gate_id,
                "gate_name": updated_gate["display_name"],
                "has_mail": has_mail,
                "updated_at": updated_gate["mailbox_updated_at"],
            }
            await self.push.broadcast([d["up_endpoint"] for d in targets], payload)
            await self.db.log_event(
                "MAILBOX_FULL" if has_mail else "MAILBOX_EMPTIED",
                gate_id=gate_id,
                details={"notified_devices": len(targets)},
            )

        return {
            "gate_id": gate_id,
            "mailbox_enabled": updated_gate["mailbox_enabled"],
            "has_mail": updated_gate["mailbox_has_mail"],
            "updated_at": updated_gate["mailbox_updated_at"],
        }

    async def handle_livekit_participant_left(self, room_name: str, identity: str) -> None:
        """Immediately terminates a session when the owning mobile client leaves its LiveKit room."""
        if not identity.startswith("device:"):
            return
        left_device_id = identity.split("device:", 1)[1]

        for gate_id, session in list(self._active_sessions.items()):
            if session.room_name == room_name:
                async with self._get_lock(gate_id):
                    cur = self._active_sessions.get(gate_id)
                    if (
                        cur is not None
                        and cur.room_name == room_name
                        and cur.state in ("CLAIMED", "PREVIEW")
                        and cur.owner_device_id == left_device_id
                    ):
                        await self._terminate_session_locked(
                            cur,
                            reason="livekit_disconnected",
                            actor_name=cur.owner_name,
                            actor_device_id=cur.owner_device_id,
                            leave_gate_call=True,
                            log_event_type="ENDED",
                        )

    # =====================================================================
    # 7. Lease Watchdog & Session Termination Helpers
    # =====================================================================

    def _require_call_and_access(self, call_id: str, device: Dict[str, Any]) -> str:
        """Resolves `call_id` to its `gate_id` and verifies the device has access to that gate."""
        gate_id = self._call_to_gate.get(call_id)
        if gate_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")
        if gate_id not in device["accessible_gate_ids"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Device has no access to this gate",
            )
        return gate_id

    async def _watchdog_loop(self) -> None:
        """Periodically checks all active sessions and force-terminates any expired leases."""
        interval = max(0.05, float(self.settings.watchdog_interval_sec))
        try:
            while True:
                await asyncio.sleep(interval)
                now_mono = time.monotonic()
                for gate_id in list(self._active_sessions.keys()):
                    async with self._get_lock(gate_id):
                        session = self._active_sessions.get(gate_id)
                        if (
                            session is not None
                            and session.state in ("CLAIMED", "PREVIEW")
                            and session.lease_expires_at > 0
                            and now_mono > session.lease_expires_at
                        ):
                            logger.warning(
                                "Lease expired for call %s on gate '%s' (owner=%s).",
                                session.call_id,
                                gate_id,
                                session.owner_name,
                            )
                            await self._terminate_session_locked(
                                session,
                                reason="lease_expired",
                                actor_name=session.owner_name,
                                actor_device_id=session.owner_device_id,
                                leave_gate_call=True,
                                log_event_type="LEASE_EXPIRED",
                            )
        except asyncio.CancelledError:
            return

    async def _terminate_session_locked(
        self,
        session: CallSession,
        *,
        reason: str,
        actor_name: Optional[str],
        actor_device_id: Optional[str] = None,
        leave_gate_call: bool = False,
        notify_ring_ended_on_gate: bool = False,
        log_event_type: Optional[str] = None,
    ) -> None:
        """Tears down a session under its gate lock, notifies the gate agent, and dismisses mobile pushes."""
        session.cancel_tasks()
        endpoints_to_clear = list(session.notified_devices.values())
        if session.owner_endpoint and session.owner_endpoint not in endpoints_to_clear:
            endpoints_to_clear.append(session.owner_endpoint)

        self._record_ended_call(session, reason, actor_name)
        if self._active_sessions.get(session.gate_id) is session:
            del self._active_sessions[session.gate_id]

        if log_event_type:
            await self.db.log_event(
                log_event_type,
                gate_id=session.gate_id,
                call_id=session.call_id,
                actor_device_id=actor_device_id,
                actor_name=actor_name,
                details={"reason": reason},
            )

        if notify_ring_ended_on_gate:
            await self.gate_hub.send_command(
                session.gate_id, {"cmd": "ring_ended", "call_id": session.call_id}
            )

        if leave_gate_call:
            await self.gate_hub.send_command(
                session.gate_id,
                {"cmd": "leave_call", "call_id": session.call_id, "reason": reason},
            )

        if endpoints_to_clear:
            payload = {
                "event": "ENDED",
                "call_id": session.call_id,
                "gate_id": session.gate_id,
                "gate_name": session.gate_name,
                "reason": reason,
                "by": actor_name,
            }
            await self.push.broadcast(endpoints_to_clear, payload)
