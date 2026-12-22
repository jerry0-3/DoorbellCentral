"""Pydantic v2 request and response schemas for DoorbellCentral API."""

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


CallStateLiteral = Literal["IDLE", "RINGING", "CLAIMED", "TRANSFERRING", "PREVIEW", "ENDED"]


# =====================================================================
# Internal Gate Schemas
# =====================================================================

class GateMailboxReport(BaseModel):
    has_mail: bool


# =====================================================================
# Mobile (Android) Schemas
# =====================================================================

class DeviceRegisterRequest(BaseModel):
    pairing_code: str = Field(min_length=4, max_length=32)
    up_endpoint: str = Field(min_length=8, max_length=512)
    user_name: Optional[str] = Field(default=None, max_length=64)


class DeviceGroupSummary(BaseModel):
    id: int
    name: str
    can_open_without_ring: bool


class DeviceProfileResponse(BaseModel):
    device_id: str
    user_name: str
    up_endpoint: str
    enabled: bool
    groups: List[DeviceGroupSummary]
    accessible_gate_ids: List[str]
    open_without_ring_gate_ids: List[str]


class DeviceRegisterResponse(BaseModel):
    device_id: str
    auth_token: str
    user_name: str
    central_base_url: str
    profile: DeviceProfileResponse


class UpdateEndpointRequest(BaseModel):
    up_endpoint: str = Field(min_length=8, max_length=512)


class TransferTargetDevice(BaseModel):
    device_id: str
    user_name: str
    gate_ids: List[str]


class TransferTargetGroup(BaseModel):
    group_id: int
    name: str
    gate_ids: List[str]


class TransferDirectoryResponse(BaseModel):
    devices: List[TransferTargetDevice]
    groups: List[TransferTargetGroup]


class ActiveCallSummary(BaseModel):
    call_id: str
    state: CallStateLiteral
    owner_device_id: Optional[str] = None
    owner_name: Optional[str] = None
    started_at: str
    button_id: Optional[str] = None
    target_name: Optional[str] = None
    is_recipient: bool = True


class GateStatusItem(BaseModel):
    gate_id: str
    display_name: str
    online: bool
    last_seen_at: Optional[str] = None
    mailbox_enabled: bool
    mailbox_has_mail: bool
    mailbox_updated_at: Optional[str] = None
    can_open_without_ring: bool
    active_call: Optional[ActiveCallSummary] = None


class ClaimCallResponse(BaseModel):
    call_id: str
    gate_id: str
    gate_name: str
    state: CallStateLiteral
    owner_token: str
    lease_ttl_sec: int
    livekit_url: str
    livekit_token: str
    room_name: str


class OpenCallRequest(BaseModel):
    owner_token: Optional[str] = None


class OpenCallResponse(BaseModel):
    status: str
    gate_id: str
    call_id: str
    auto_hangup_sec: Optional[float] = None


class TransferCallRequest(BaseModel):
    owner_token: str
    target_device_id: Optional[str] = None
    target_group_id: Optional[int] = None

    @field_validator("target_group_id")
    @classmethod
    def check_target(cls, v: Optional[int], info) -> Optional[int]:
        dev_id = info.data.get("target_device_id")
        if not dev_id and v is None:
            raise ValueError("Either target_device_id or target_group_id must be provided")
        return v


class OwnerTokenRequest(BaseModel):
    owner_token: str


# =====================================================================
# Admin Panel Schemas
# =====================================================================

class AdminLoginRequest(BaseModel):
    password: str = Field(min_length=1)


class GateCreateRequest(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9_-]{2,32}$")
    display_name: str = Field(min_length=1, max_length=64)
    ring_timeout_sec: int = Field(default=45, ge=5, le=300)
    transfer_timeout_sec: int = Field(default=20, ge=5, le=180)
    auto_hangup_after_open_sec: float = Field(default=3.0, ge=0.0, le=60.0)
    transfer_fallback_to_caller: bool = True
    mailbox_enabled: bool = False
    enabled: bool = True


class GateUpdateRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=64)
    ring_timeout_sec: int = Field(default=45, ge=5, le=300)
    transfer_timeout_sec: int = Field(default=20, ge=5, le=180)
    auto_hangup_after_open_sec: float = Field(default=3.0, ge=0.0, le=60.0)
    transfer_fallback_to_caller: bool = True
    mailbox_enabled: bool = False
    enabled: bool = True


class GroupUpsertRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=256)
    can_open_without_ring: bool = False
    gate_ids: List[str] = Field(default_factory=list)


class DeviceAdminUpdateRequest(BaseModel):
    user_name: str = Field(min_length=1, max_length=64)
    enabled: bool = True
    group_ids: List[int] = Field(default_factory=list)


class PairingTokenCreateRequest(BaseModel):
    suggested_user_name: str = Field(min_length=1, max_length=64)
    group_ids: List[int] = Field(default_factory=list)
    ttl_minutes: int = Field(default=60, ge=5, le=10080)


class GateButtonUpsertRequest(BaseModel):
    button_id: str = Field(pattern=r"^[a-z0-9_-]{1,32}$")
    display_name: str = Field(min_length=1, max_length=80)
    serial_code_hint: str = Field(default="", max_length=32)
    group_ids: List[int] = Field(default_factory=list)

    @field_validator("button_id")
    @classmethod
    def forbid_reserved_all(cls, val: str) -> str:
        if val == "all":
            raise ValueError("'all' is reserved for the general doorbell button")
        return val


class GateButtonUpdateRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    serial_code_hint: str = Field(default="", max_length=32)
    group_ids: List[int] = Field(default_factory=list)


class AdminTestRingRequest(BaseModel):
    button_id: Optional[str] = None


class RoutingStepSchema(BaseModel):
    delay_sec: int = Field(ge=0, le=300)
    group_id: int


class RoutingRuleUpsertRequest(BaseModel):
    gate_id: str
    button_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=80)
    priority: int = Field(default=10, ge=0, le=1000)
    # 0..6 = Poniedziałek..Niedziela, 7 = Święta ustawowe (PL)
    days_of_week: List[int] = Field(min_length=1, max_length=8)
    start_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    notification_channel: str = Field(default="", max_length=64)
    enabled: bool = True
    steps: List[RoutingStepSchema] = Field(min_length=1)

    @field_validator("button_id")
    @classmethod
    def normalize_button_id(cls, val: Optional[str]) -> Optional[str]:
        if val is None:
            return None
        cleaned = val.strip()
        if not cleaned or cleaned == "all":
            return None
        return cleaned

    @field_validator("days_of_week")
    @classmethod
    def validate_days(cls, days: List[int]) -> List[int]:
        unique = sorted(set(days))
        if any(d < 0 or d > 7 for d in unique):
            raise ValueError("days_of_week values must be in 0 (Mon) .. 6 (Sun) or 7 (Polish Holiday)")
        return unique


class MailboxRoutesUpdateRequest(BaseModel):
    group_ids: List[int] = Field(default_factory=list)


class RoutingSimulateRequest(BaseModel):
    gate_id: str
    button_id: Optional[str] = None
    day_of_week: int = Field(default=0, ge=0, le=7)
    date_iso: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    time_hhmm: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class SystemSettingsUpdateRequest(BaseModel):
    open_policy: Literal["strict", "loose"] = "strict"
    lease_ttl_sec: int = Field(default=15, ge=5, le=120)
    ntfy_broker_url: str = Field(min_length=7, max_length=256)
    central_public_url: str = Field(default="", max_length=256)


class AdminPasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=6, max_length=128)
    confirm_password: Optional[str] = Field(default=None, max_length=128)


class BackupImportRequest(BaseModel):
    data: Dict[str, Any]
