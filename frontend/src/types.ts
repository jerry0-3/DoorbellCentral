export interface ActiveCallInfo {
  call_id: string;
  state: "IDLE" | "RINGING" | "CLAIMED" | "TRANSFERRING" | "PREVIEW" | "ENDED";
  owner_name: string | null;
  started_at: string;
  button_id?: string | null;
  target_name?: string | null;
}

export interface GateButtonItem {
  gate_id: string;
  button_id: string;
  display_name: string;
  serial_code_hint: string;
  group_ids: number[];
  groups: { id: number; name: string }[];
}

export interface GateAdminItem {
  id: string;
  display_name: string;
  ring_timeout_sec: number;
  transfer_timeout_sec: number;
  auto_hangup_after_open_sec: number;
  transfer_fallback_to_caller: boolean;
  mailbox_enabled: boolean;
  mailbox_has_mail: boolean;
  mailbox_updated_at: string | null;
  enabled: boolean;
  created_at: string;
  online: boolean;
  last_seen_at: string | null;
  mailbox_group_ids: number[];
  buttons?: GateButtonItem[];
  active_call: ActiveCallInfo | null;
}

export interface GroupItem {
  id: number;
  name: string;
  description: string;
  can_open_without_ring: boolean;
  gate_ids: string[];
}

export interface DeviceItem {
  device_id: string;
  user_name: string;
  up_endpoint: string;
  enabled: boolean;
  created_at: string;
  last_seen_at: string | null;
  groups: { id: number; name: string; can_open_without_ring: boolean }[];
  group_ids: number[];
  accessible_gate_ids: string[];
  open_without_ring_gate_ids: string[];
}

export interface PairingQrPayload {
  central_url: string;
  pairing_code: string;
  suggested_name: string;
  ntfy_url: string;
}

export interface PairingTokenItem {
  code: string;
  suggested_user_name: string;
  group_ids: number[];
  created_at: string;
  expires_at: string;
  used_at: string | null;
  used_by_device_id?: string | null;
  qr_payload: PairingQrPayload;
}

export interface RoutingStepItem {
  step_order?: number;
  delay_sec: number;
  group_id: number;
  group_name?: string;
}

export interface RoutingRuleItem {
  id: number;
  gate_id: string;
  button_id: string | null;
  name: string;
  priority: number;
  days_of_week: number[];
  start_time: string;
  end_time: string;
  notification_channel: string;
  enabled: boolean;
  steps: RoutingStepItem[];
}

export interface SimulationResult {
  gate_id: string;
  button_id: string | null;
  target_display_name: string | null;
  effective_day: number;
  holiday_name: string | null;
  matched_rule_id: number | null;
  matched_rule_name: string;
  notification_channel: string;
  waves: {
    delay_sec: number;
    group_id: number | null;
    group_name: string;
    devices: { device_id: string; user_name: string }[];
  }[];
}

export interface EventLogItem {
  id: number;
  timestamp: string;
  gate_id: string | null;
  call_id: string | null;
  event_type: string;
  actor_device_id: string | null;
  actor_name: string | null;
  details: Record<string, unknown>;
}

export interface DashboardData {
  gates: GateAdminItem[];
  stats: {
    total_gates: number;
    online_gates: number;
    total_devices: number;
    active_devices: number;
    total_groups: number;
    gates_with_mail: number;
  };
  recent_logs: EventLogItem[];
  central_base_url: string;
  ntfy_broker_url: string;
}

export interface SystemSettingsData {
  open_policy: "strict" | "loose";
  lease_ttl_sec: number;
  ntfy_broker_url: string;
  central_public_url: string;
  effective_central_url: string;
}
