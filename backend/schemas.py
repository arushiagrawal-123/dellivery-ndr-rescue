"""Pydantic v2 schemas for API endpoints, eval hooks, and LLM structured outputs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

LanguageCode = Literal["en", "hinglish", "hi", "ta"]
SlotName = Literal["morning", "afternoon", "evening"]
IntentType = Literal[
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "confirm",
    "reject",
    "opt_out",
    "abuse",
    "off_topic",
    "demand_discount",
    "provide_info",
    "unclear",
]


class ExtractedTurn(BaseModel):
    """Structured JSON schema returned by the LLM (Gemini / Groq) or rule fallback."""

    intent: IntentType = "unclear"
    language: LanguageCode = "en"
    # Re-attempt slots
    day_offset: Optional[int] = Field(default=None, description="0=today, 1=tomorrow, 2=day after tomorrow, 3=in 3 days")
    date_iso: Optional[str] = Field(default=None, description="YYYY-MM-DD if explicitly stated")
    slot: Optional[SlotName] = None
    # Address slots
    line1: Optional[str] = None
    landmark: Optional[str] = None
    city: Optional[str] = None
    pincode: Optional[str] = None
    # Metadata
    note: Optional[str] = None
    rto_reason: Optional[str] = None
    confidence: float = 0.8


# ---------- Exact Eval Hooks ----------

class EvalCreateConversationRequest(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessageItem(BaseModel):
    text: str


class EvalCreateConversationResponse(BaseModel):
    conversation_id: str
    messages: List[EvalMessageItem]


class EvalSendMessageRequest(BaseModel):
    text: str


class EvalSendMessageResponse(BaseModel):
    messages: List[EvalMessageItem]


# ---------- Ops Console & Chat API ----------

class MessageOut(BaseModel):
    id: int
    role: str
    text: str
    language: Optional[str] = None
    guardrail_triggered: bool = False
    llm_provider: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class TimelineEventOut(BaseModel):
    id: int
    awb: str
    conversation_id: Optional[str] = None
    event_type: str
    actor: str
    summary: str
    payload: Optional[Dict[str, Any]] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class WritebackLedgerOut(BaseModel):
    id: int
    idempotency_key: str
    awb: str
    action: str
    endpoint: str
    canonical_payload: Dict[str, Any]
    status: str
    attempts: int
    http_status: Optional[int] = None
    reconciled: bool
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class VoiceCallOut(BaseModel):
    id: int
    call_sid: str
    provider: str
    language: str
    status: str
    script_preview: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ShipmentOut(BaseModel):
    id: int
    awb: str
    ndr_id: Optional[str] = None
    brand: str
    reason_code: str
    courier_remark: Optional[str] = None
    attempt_no: int
    attempted_at: Optional[str] = None
    payment_mode: str
    cod_amount: float
    customer_name: str
    customer_phone_masked: str
    preferred_language: Optional[str] = None
    address_line1: Optional[str] = None
    address_landmark: Optional[str] = None
    address_city: Optional[str] = None
    address_pincode: Optional[str] = None
    items: Optional[List[Dict[str, Any]]] = None
    tms_status: str
    source: str


class ConversationSummaryOut(BaseModel):
    id: str
    awb: str
    brand: str
    reason_code: str
    courier_remark: Optional[str] = None
    customer_name: str
    city: Optional[str] = None
    cod_amount: float
    status: str
    outcome: Optional[str] = None
    language: str
    opted_out: bool
    human_takeover: bool
    reminder_sent: bool
    estimated_cost_inr: float
    message_count: int
    last_message_preview: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    resolved_at: Optional[datetime] = None


class ConversationDetailOut(BaseModel):
    id: str
    status: str
    outcome: Optional[str] = None
    language: str
    pending_action: Optional[Dict[str, Any]] = None
    opted_out: bool
    human_takeover: bool
    reminder_sent: bool
    reminder_sent_at: Optional[datetime] = None
    abuse_count: int
    total_prompt_tokens: int
    total_completion_tokens: int
    estimated_cost_inr: float
    last_llm_provider: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    resolved_at: Optional[datetime] = None
    shipment: ShipmentOut
    messages: List[MessageOut]
    timeline: List[TimelineEventOut]
    writebacks: List[WritebackLedgerOut]
    voice_calls: List[VoiceCallOut]


class MetricsOut(BaseModel):
    contacted: int
    resolved: int
    rescued: int
    rto_count: int
    opted_out_count: int
    human_takeover_count: int
    awaiting_confirmation_count: int
    rescued_pct: float
    avg_time_to_resolve_minutes: float
    median_time_to_resolve_minutes: float
    estimated_savings_inr: float
    rto_cost_inr: float
    avg_cost_per_rescued_inr: float
    by_reason: Dict[str, int]
    by_language: Dict[str, int]
    by_outcome: Dict[str, int]
    by_brand: Dict[str, int]


class SendMessageRequest(BaseModel):
    text: str


class TakeoverRequest(BaseModel):
    enabled: bool


class OpsMessageRequest(BaseModel):
    text: str


class CreateSandboxNdrRequest(BaseModel):
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str = "en"
    customer_name: str = "Aarav Verma"
    brand: str = "boAt"
    city: str = "Bengaluru"
    pincode: str = "560038"
    cod_amount: float = 899.0
    use_remote_tms: bool = True


class SyncTmsRequest(BaseModel):
    tms_api_key: Optional[str] = None
    status: str = "open"
    max_pages: int = 2


class BrandConfigOut(BaseModel):
    brand: str
    tone: str
    allowed_actions: List[str]
    languages: List[str]
    escalation_email: Optional[str] = None
    custom_note: Optional[str] = None

    model_config = {"from_attributes": True}


class BrandConfigUpdate(BaseModel):
    tone: str
    allowed_actions: List[str]
    languages: List[str]
    escalation_email: Optional[str] = None
    custom_note: Optional[str] = None
