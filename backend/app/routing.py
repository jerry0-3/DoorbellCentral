"""Schedule, Polish holiday & multi-button cascade routing engine for DoorbellCentral."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from app.db import Database
from app.holidays import effective_routing_day


@dataclass
class PlannedWave:
    """Single timed notification wave in a resolved cascade routing plan."""

    delay_sec: int
    group_id: Optional[int]
    group_name: str
    devices: List[Dict[str, Any]]


@dataclass
class RoutingPlan:
    """Complete resolved routing decision for a gate ring event."""

    gate_id: str
    button_id: Optional[str]
    target_display_name: Optional[str]
    effective_day: int
    holiday_name: Optional[str]
    matched_rule_id: Optional[int]
    matched_rule_name: str
    notification_channel: str
    waves: List[PlannedWave]


def _parse_minutes(hhmm: str) -> int:
    """Converts a 24-hour 'HH:MM' string into minutes since midnight."""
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
    return cur_m >= start_m or cur_m <= end_m


def _rule_matches_button(rule_button_id: Optional[str], requested_button_id: Optional[str]) -> bool:
    """Checks whether a routing rule's button scope matches the triggered button ID (supports '*' wildcard)."""
    r_btn = (rule_button_id or "").strip() or None
    if r_btn == "all":
        r_btn = None

    if r_btn == "*":
        return True
    return r_btn == requested_button_id


async def resolve_routing_plan(
    db: Database,
    gate_id: str,
    *,
    button_id: Optional[str] = None,
    button_label: Optional[str] = None,
    day_of_week: Optional[int] = None,
    for_date: Optional[date] = None,
    time_hhmm: Optional[str] = None,
) -> RoutingPlan:
    """
    Finds the highest-priority matching routing rule for `(gate_id, button_id)` at `(day, time_hhmm)`.
    - Automatically evaluates Polish statutory public holidays (`day_of_week = 7`).
    - For targeted buttons (`button_id` e.g. 'pietro_1'), prefers matching schedule rules for that button;
      if none match, routes directly to the button's assigned `gate_button_groups`.
    """
    norm_btn = (button_id or "").strip() or None
    if norm_btn == "all":
        norm_btn = None

    holiday_name: Optional[str] = None
    if for_date is not None:
        eff_day, holiday_name = effective_routing_day(for_date)
    elif day_of_week is not None:
        eff_day = day_of_week
    else:
        now_local = datetime.now()
        eff_day, holiday_name = effective_routing_day(now_local.date())
        if time_hhmm is None:
            time_hhmm = now_local.strftime("%H:%M")

    if time_hhmm is None:
        time_hhmm = datetime.now().strftime("%H:%M")

    button_cfg: Optional[Dict[str, Any]] = None
    target_display_name: Optional[str] = None
    if norm_btn is not None:
        button_cfg = await db.get_gate_button(gate_id, norm_btn)
        target_display_name = (
            (button_cfg["display_name"] if button_cfg else None)
            or (button_label or "").strip()
            or norm_btn
        )

    rules = await db.list_routing_rules(gate_id)
    # Sortujemy po priorytecie, a przy równym priorytecie reguła dedykowana przyciskowi przed '*'
    candidates = sorted(
        rules,
        key=lambda r: (
            r["priority"],
            0 if ((r.get("button_id") or None) == norm_btn) else 1,
            r["id"],
        ),
    )

    matched: Optional[Dict[str, Any]] = None
    for rule in candidates:
        if not rule["enabled"]:
            continue
        if not _rule_matches_button(rule.get("button_id"), norm_btn):
            continue
        if eff_day not in rule["days_of_week"]:
            continue
        if time_in_window(time_hhmm, rule["start_time"], rule["end_time"]):
            matched = rule
            break

    default_channel = f"ring_{gate_id}"
    if matched is not None:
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
            button_id=norm_btn,
            target_display_name=target_display_name,
            effective_day=eff_day,
            holiday_name=holiday_name,
            matched_rule_id=matched["id"],
            matched_rule_name=matched["name"],
            notification_channel=channel,
            waves=waves,
        )

    # Brak dopasowanej reguły harmonogramu:
    # 1) Jeśli to dedykowany przycisk (np. pierwsze piętro) z przypisanymi grupami -> dzwoń wyłącznie do tych grup!
    if norm_btn is not None and button_cfg is not None and button_cfg["groups"]:
        waves = []
        for grp in button_cfg["groups"]:
            devices = await db.get_devices_for_group_and_gate(grp["id"], gate_id)
            waves.append(
                PlannedWave(
                    delay_sec=0,
                    group_id=grp["id"],
                    group_name=grp["name"],
                    devices=devices,
                )
            )
        return RoutingPlan(
            gate_id=gate_id,
            button_id=norm_btn,
            target_display_name=target_display_name,
            effective_day=eff_day,
            holiday_name=holiday_name,
            matched_rule_id=None,
            matched_rule_name=f"Grupy przycisku „{target_display_name}”",
            notification_channel=default_channel,
            waves=waves,
        )

    # 2) Jeśli to przycisk dedykowany bez skonfigurowanych jeszcze grup — nie budzimy całego domu, zwracamy pustą falę z ostrzeżeniem
    if norm_btn is not None and button_cfg is not None and not button_cfg["groups"]:
        return RoutingPlan(
            gate_id=gate_id,
            button_id=norm_btn,
            target_display_name=target_display_name,
            effective_day=eff_day,
            holiday_name=holiday_name,
            matched_rule_id=None,
            matched_rule_name=f"Przycisk „{target_display_name}” (brak przypisanych grup!)",
            notification_channel=default_channel,
            waves=[],
        )

    # 3) Dzwonek ogólny ("wszyscy") bez pasującej reguły -> fallback do wszystkich uprawnionych do tej bramy
    fallback_devices = await db.get_all_devices_with_gate_access(gate_id)
    return RoutingPlan(
        gate_id=gate_id,
        button_id=norm_btn,
        target_display_name=target_display_name,
        effective_day=eff_day,
        holiday_name=holiday_name,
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
