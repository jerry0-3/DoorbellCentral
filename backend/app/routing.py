"""Schedule & cascade routing engine for DoorbellCentral."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.db import Database


@dataclass
class PlannedWave:
    delay_sec: int
    group_id: Optional[int]
    group_name: str
    devices: List[Dict[str, Any]]


@dataclass
class RoutingPlan:
    gate_id: str
    matched_rule_id: Optional[int]
    matched_rule_name: str
    notification_channel: str
    waves: List[PlannedWave]


def _parse_minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def time_in_window(current_hhmm: str, start_hhmm: str, end_hhmm: str) -> bool:
    """
    Evaluates if `current_hhmm` falls within `[start_hhmm, end_hhmm]` (inclusive).
    Supports overnight spans such as '22:00' -> '06:00'.
    """
    cur_m = _parse_minutes(current_hhmm)
    start_m = _parse_minutes(start_hhmm)
    end_m = _parse_minutes(end_hhmm)

    if start_m <= end_m:
        return start_m <= cur_m <= end_m
    # Przedział przechodzący przez północ
    return cur_m >= start_m or cur_m <= end_m


async def resolve_routing_plan(
    db: Database,
    gate_id: str,
    *,
    day_of_week: Optional[int] = None,
    time_hhmm: Optional[str] = None,
) -> RoutingPlan:
    """
    Finds the highest-priority matching routing rule for `gate_id` at `(day_of_week, time_hhmm)`
    and resolves target devices (strictly enforcing `group_gates` access).
    """
    if day_of_week is None or time_hhmm is None:
        now_local = datetime.now()
        day_of_week = now_local.weekday()
        time_hhmm = now_local.strftime("%H:%M")

    rules = await db.list_routing_rules(gate_id)
    matched: Optional[Dict[str, Any]] = None
    for rule in rules:
        if not rule["enabled"]:
            continue
        if day_of_week not in rule["days_of_week"]:
            continue
        if time_in_window(time_hhmm, rule["start_time"], rule["end_time"]):
            matched = rule
            break

    default_channel = f"ring_{gate_id}"
    if matched is None:
        # Fallback: powiadom wszystkie urządzenia mające dostęp do tej bramy bez opóźnienia
        fallback_devices = await db.get_all_devices_with_gate_access(gate_id)
        return RoutingPlan(
            gate_id=gate_id,
            matched_rule_id=None,
            matched_rule_name="Domyślny fallback (wszyscy z dostępem do bramy)",
            notification_channel=default_channel,
            waves=[
                PlannedWave(
                    delay_sec=0,
                    group_id=None,
                    group_name="Wszyscy uprawnieni",
                    devices=fallback_devices,
                )
            ],
        )

    channel = (matched["notification_channel"] or "").strip() or default_channel
    waves: List[PlannedWave] = []
    steps_sorted = sorted(matched["steps"], key=lambda s: (s["delay_sec"], s["step_order"]))
    for step in steps_sorted:
        devices = await db.get_devices_for_group_and_gate(step["group_id"], gate_id)
        waves.append(
            PlannedWave(
                delay_sec=int(step["delay_sec"]),
                group_id=int(step["group_id"]),
                group_name=step["group_name"],
                devices=devices,
            )
        )

    return RoutingPlan(
        gate_id=gate_id,
        matched_rule_id=matched["id"],
        matched_rule_name=matched["name"],
        notification_channel=channel,
        waves=waves,
    )
