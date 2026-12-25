"""SQLAlchemy ORM models for shipments, conversations, timelines, and ledger."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    awb: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    ndr_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    brand: Mapped[str] = mapped_column(String(128), index=True, default="Unknown")
    reason_code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    courier_remark: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    attempted_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    payment_mode: Mapped[str] = mapped_column(String(32), default="COD")
    cod_amount: Mapped[float] = mapped_column(Float, default=0.0)

    # Customer PII stored only in DB / unmasked for outbound delivery — never in LLM prompts or logs
    customer_name: Mapped[str] = mapped_column(String(256), default="Customer")
    customer_phone: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    customer_email: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    preferred_language: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    address_line1: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    address_landmark: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    address_city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    address_pincode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    items: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    tms_status: Mapped[str] = mapped_column(String(32), default="open", index=True)
    source: Mapped[str] = mapped_column(String(32), default="seed")  # seed | tms | sandbox | eval

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    conversations: Mapped[List["Conversation"]] = relationship(
        "Conversation", back_populates="shipment", cascade="all, delete-orphan"
    )
    timeline_events: Mapped[List["TimelineEvent"]] = relationship(
        "TimelineEvent", back_populates="shipment", cascade="all, delete-orphan"
    )


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    # Conversation lifecycle
    status: Mapped[str] = mapped_column(String(32), default="open", index=True)
    # open | awaiting_confirmation | resolved | rto | opted_out | escalated | closed_politely
    outcome: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    # reattempt | address_update | prepaid | rto | opt_out | close_politely | no_reply | voice_escalated
    language: Mapped[str] = mapped_column(String(16), default="en", index=True)
    # en | hinglish | hi | ta

    pending_action: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    partial_slots: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    human_takeover: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    abuse_count: Mapped[int] = mapped_column(Integer, default=0)

    # Optional per-conversation TMS API key override (used by eval hooks; never returned by API)
    tms_api_key_override: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)

    # Cost / token accounting for Ritu's < INR 10 per rescued shipment KPI
    total_prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, default=0.0)
    last_llm_provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    shipment: Mapped["Shipment"] = relationship("Shipment", back_populates="conversations")
    messages: Mapped[List["Message"]] = relationship(
        "Message", back_populates="conversation", order_by="Message.id", cascade="all, delete-orphan"
    )
    voice_calls: Mapped[List["VoiceCallLog"]] = relationship(
        "VoiceCallLog", back_populates="conversation", order_by="VoiceCallLog.id", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # assistant | customer | ops | system
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    guardrail_triggered: Mapped[bool] = mapped_column(Boolean, default=False)
    llm_provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")


class TimelineEvent(Base):
    __tablename__ = "timeline_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shipment_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True, nullable=True
    )
    conversation_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    actor: Mapped[str] = mapped_column(String(32), default="system")  # system | agent | customer | ops | tms
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    shipment: Mapped[Optional["Shipment"]] = relationship("Shipment", back_populates="timeline_events")


class WritebackLedger(Base):
    """Idempotent write-back ledger persisted BEFORE calling the TMS."""

    __tablename__ = "writeback_ledger"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_ledger_idempotency_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    # reattempt | address | payment-mode | rto | opt-out
    endpoint: Mapped[str] = mapped_column(String(256), nullable=False)
    canonical_payload: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    # pending | succeeded | reconciled_succeeded | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    response_body: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reconciled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PincodeCache(Base):
    __tablename__ = "pincode_cache"

    pincode: Mapped[str] = mapped_column(String(16), primary_key=True)
    serviceable: Mapped[bool] = mapped_column(Boolean, default=False)
    city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    state: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    raw_response: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="tms")  # tms | fallback
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BrandConfigModel(Base):
    __tablename__ = "brand_configs"

    brand: Mapped[str] = mapped_column(String(128), primary_key=True)
    tone: Mapped[str] = mapped_column(String(64), default="friendly_helpful")
    allowed_actions: Mapped[List[str]] = mapped_column(JSON, default=list)
    languages: Mapped[List[str]] = mapped_column(JSON, default=list)
    escalation_email: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    custom_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class VoiceCallLog(Base):
    __tablename__ = "voice_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    call_sid: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), default="simulated")  # twilio | simulated
    language: Mapped[str] = mapped_column(String(16), default="en")
    status: Mapped[str] = mapped_column(String(32), default="queued")
    script_preview: Mapped[Text] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="voice_calls")
