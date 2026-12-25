"""Main Ops Console, WhatsApp Sandbox Chat, Brand Config, and TMS sync REST API."""

from __future__ import annotations

import logging
import statistics
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, or_
from sqlalchemy.orm import Session

from backend.agent import NDRRescueAgent, load_brand_config_file
from backend.config import get_settings
from backend.database import get_db
from backend.models import (
    BrandConfigModel,
    Conversation,
    Message,
    Shipment,
    TimelineEvent,
    VoiceCallLog,
    WritebackLedger,
)
from backend.safety import mask_phone_display
from backend.schemas import (
    BrandConfigOut,
    BrandConfigUpdate,
    ConversationDetailOut,
    ConversationSummaryOut,
    CreateSandboxNdrRequest,
    MessageOut,
    MetricsOut,
    OpsMessageRequest,
    SendMessageRequest,
    ShipmentOut,
    SyncTmsRequest,
    TakeoverRequest,
    TimelineEventOut,
    VoiceCallOut,
    WritebackLedgerOut,
)
from backend.services.voice_stub import initiate_voice_escalation
from backend.services.writeback import record_timeline_event
from backend.tms_client import TMSClient, TMSError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["ops"])


def _to_shipment_out(s: Shipment) -> ShipmentOut:
    return ShipmentOut(
        id=s.id,
        awb=s.awb,
        ndr_id=s.ndr_id,
        brand=s.brand,
        reason_code=s.reason_code,
        courier_remark=s.courier_remark,
        attempt_no=s.attempt_no,
        attempted_at=s.attempted_at,
        payment_mode=s.payment_mode,
        cod_amount=s.cod_amount,
        customer_name=s.customer_name,
        customer_phone_masked=mask_phone_display(s.customer_phone),
        preferred_language=s.preferred_language,
        address_line1=s.address_line1,
        address_landmark=s.address_landmark,
        address_city=s.address_city,
        address_pincode=s.address_pincode,
        items=s.items,
        tms_status=s.tms_status,
        source=s.source,
    )


def _to_conversation_detail(db: Session, conv: Conversation) -> ConversationDetailOut:
    shipment = db.get(Shipment, conv.shipment_id)
    if shipment is None:
        raise HTTPException(status_code=404, detail="Shipment not found")

    messages = (
        db.query(Message)
        .filter(Message.conversation_id == conv.id)
        .order_by(Message.id.asc())
        .all()
    )
    timeline = (
        db.query(TimelineEvent)
        .filter(
            or_(
                TimelineEvent.conversation_id == conv.id,
                TimelineEvent.awb == conv.awb,
            )
        )
        .order_by(TimelineEvent.created_at.asc(), TimelineEvent.id.asc())
        .all()
    )
    writebacks = (
        db.query(WritebackLedger)
        .filter(WritebackLedger.awb == conv.awb)
        .order_by(WritebackLedger.id.desc())
        .all()
    )
    voice_calls = (
        db.query(VoiceCallLog)
        .filter(VoiceCallLog.conversation_id == conv.id)
        .order_by(VoiceCallLog.id.desc())
        .all()
    )
    return ConversationDetailOut(
        id=conv.id,
        status=conv.status,
        outcome=conv.outcome,
        language=conv.language,
        pending_action=conv.pending_action,
        opted_out=conv.opted_out,
        human_takeover=conv.human_takeover,
        reminder_sent=conv.reminder_sent,
        reminder_sent_at=conv.reminder_sent_at,
        abuse_count=conv.abuse_count,
        total_prompt_tokens=conv.total_prompt_tokens,
        total_completion_tokens=conv.total_completion_tokens,
        estimated_cost_inr=conv.estimated_cost_inr,
        last_llm_provider=conv.last_llm_provider,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        resolved_at=conv.resolved_at,
        shipment=_to_shipment_out(shipment),
        messages=[MessageOut.model_validate(m) for m in messages],
        timeline=[TimelineEventOut.model_validate(t) for t in timeline],
        writebacks=[WritebackLedgerOut.model_validate(w) for w in writebacks],
        voice_calls=[VoiceCallOut.model_validate(v) for v in voice_calls],
    )


@router.get("/health")
def health() -> Dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "eval_hooks_enabled": settings.enable_eval_hooks,
        "gemini_configured": bool(settings.gemini_api_key),
        "groq_configured": bool(settings.groq_api_key),
        "tms_configured": bool(settings.tms_api_key),
    }


@router.get("/metrics", response_model=MetricsOut)
def get_metrics(db: Session = Depends(get_db)) -> MetricsOut:
    settings = get_settings()
    convs = db.query(Conversation).all()
    shipments_map = {s.id: s for s in db.query(Shipment).all()}

    contacted = len(convs)
    rescued = sum(1 for c in convs if c.outcome in ("reattempt", "address_update", "prepaid"))
    rto_count = sum(1 for c in convs if c.outcome == "rto")
    opted_out_count = sum(1 for c in convs if c.opted_out)
    human_takeover_count = sum(1 for c in convs if c.human_takeover)
    awaiting_confirmation_count = sum(1 for c in convs if c.status == "awaiting_confirmation")
    resolved = sum(
        1 for c in convs if c.status in ("resolved", "rto", "opted_out", "closed_politely")
    )

    rescued_pct = round((rescued / contacted) * 100, 1) if contacted else 0.0

    resolve_minutes: List[float] = []
    for c in convs:
        if c.resolved_at and c.created_at:
            r_at = c.resolved_at if c.resolved_at.tzinfo else c.resolved_at.replace(tzinfo=timezone.utc)
            c_at = c.created_at if c.created_at.tzinfo else c.created_at.replace(tzinfo=timezone.utc)
            mins = max(0.2, (r_at - c_at).total_seconds() / 60.0)
            resolve_minutes.append(mins)

    avg_ttr = round(sum(resolve_minutes) / len(resolve_minutes), 1) if resolve_minutes else 0.0
    median_ttr = round(statistics.median(resolve_minutes), 1) if resolve_minutes else 0.0

    total_cost_inr = sum(c.estimated_cost_inr for c in convs)
    avg_cost_per_rescued = round(total_cost_inr / rescued, 4) if rescued else 0.0

    by_reason = Counter(
        shipments_map[c.shipment_id].reason_code
        for c in convs
        if c.shipment_id in shipments_map
    )
    by_language = Counter(c.language for c in convs)
    by_outcome = Counter(c.outcome or "pending" for c in convs)
    by_brand = Counter(
        shipments_map[c.shipment_id].brand
        for c in convs
        if c.shipment_id in shipments_map
    )

    return MetricsOut(
        contacted=contacted,
        resolved=resolved,
        rescued=rescued,
        rto_count=rto_count,
        opted_out_count=opted_out_count,
        human_takeover_count=human_takeover_count,
        awaiting_confirmation_count=awaiting_confirmation_count,
        rescued_pct=rescued_pct,
        avg_time_to_resolve_minutes=avg_ttr,
        median_time_to_resolve_minutes=median_ttr,
        estimated_savings_inr=round(rescued * settings.rto_cost_inr, 2),
        rto_cost_inr=settings.rto_cost_inr,
        avg_cost_per_rescued_inr=avg_cost_per_rescued,
        by_reason=dict(by_reason),
        by_language=dict(by_language),
        by_outcome=dict(by_outcome),
        by_brand=dict(by_brand),
    )


@router.get("/conversations", response_model=List[ConversationSummaryOut])
def list_conversations(
    status: Optional[str] = Query(default=None),
    reason: Optional[str] = Query(default=None),
    language: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, description="Search by AWB, customer name, or city"),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> List[ConversationSummaryOut]:
    query = db.query(Conversation, Shipment).join(Shipment, Conversation.shipment_id == Shipment.id)
    if status and status != "all":
        query = query.filter(Conversation.status == status)
    if reason and reason != "all":
        query = query.filter(Shipment.reason_code == reason)
    if language and language != "all":
        query = query.filter(Conversation.language == language)
    if brand and brand != "all":
        query = query.filter(Shipment.brand == brand)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Shipment.awb.ilike(like),
                Shipment.customer_name.ilike(like),
                Shipment.address_city.ilike(like),
                Shipment.brand.ilike(like),
            )
        )

    rows = query.order_by(desc(Conversation.updated_at)).limit(limit).all()
    summaries: List[ConversationSummaryOut] = []
    for conv, shipment in rows:
        msgs = (
            db.query(Message)
            .filter(Message.conversation_id == conv.id)
            .order_by(desc(Message.id))
            .all()
        )
        preview = msgs[0].text[:110] if msgs else None
        summaries.append(
            ConversationSummaryOut(
                id=conv.id,
                awb=shipment.awb,
                brand=shipment.brand,
                reason_code=shipment.reason_code,
                courier_remark=shipment.courier_remark,
                customer_name=shipment.customer_name,
                city=shipment.address_city,
                cod_amount=shipment.cod_amount,
                status=conv.status,
                outcome=conv.outcome,
                language=conv.language,
                opted_out=conv.opted_out,
                human_takeover=conv.human_takeover,
                reminder_sent=conv.reminder_sent,
                estimated_cost_inr=conv.estimated_cost_inr,
                message_count=len(msgs),
                last_message_preview=preview,
                created_at=conv.created_at,
                updated_at=conv.updated_at,
                resolved_at=conv.resolved_at,
            )
        )
    return summaries


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
def get_conversation(conversation_id: str, db: Session = Depends(get_db)) -> ConversationDetailOut:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return _to_conversation_detail(db, conv)


@router.post("/conversations/{conversation_id}/messages", response_model=ConversationDetailOut)
async def send_customer_chat_message(
    conversation_id: str,
    body: SendMessageRequest,
    db: Session = Depends(get_db),
) -> ConversationDetailOut:
    """Send a customer message in the WhatsApp Sandbox Chat and get the AI response."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    agent = NDRRescueAgent()
    await agent.handle_customer_message(
        db,
        conv,
        body.text,
        dry_run_writeback=not bool(conv.tms_api_key_override or get_settings().tms_api_key),
    )
    db.refresh(conv)
    return _to_conversation_detail(db, conv)


@router.post("/conversations/{conversation_id}/takeover", response_model=ConversationDetailOut)
def toggle_human_takeover(
    conversation_id: str,
    body: TakeoverRequest,
    db: Session = Depends(get_db),
) -> ConversationDetailOut:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.human_takeover = body.enabled
    db.commit()
    record_timeline_event(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="human_takeover_toggled",
        actor="ops",
        summary=f"Human takeover {'ENABLED (AI paused)' if body.enabled else 'DISABLED (AI resumed)'}.",
        payload={"enabled": body.enabled},
    )
    db.refresh(conv)
    return _to_conversation_detail(db, conv)


@router.post("/conversations/{conversation_id}/ops-message", response_model=ConversationDetailOut)
def send_ops_message(
    conversation_id: str,
    body: OpsMessageRequest,
    db: Session = Depends(get_db),
) -> ConversationDetailOut:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.opted_out:
        raise HTTPException(
            status_code=400, detail="Cannot message an opted-out customer (STOP legal guardrail)."
        )
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="Message text cannot be empty.")

    msg = Message(
        conversation_id=conv.id,
        role="ops",
        text=body.text.strip(),
        language=conv.language,
        llm_provider="human_ops",
    )
    db.add(msg)
    conv.human_takeover = True
    conv.updated_at = datetime.now(timezone.utc)
    db.commit()
    record_timeline_event(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="ops_message_sent",
        actor="ops",
        summary="Ops desk agent sent a manual reply.",
    )
    db.refresh(conv)
    return _to_conversation_detail(db, conv)


@router.post("/conversations/{conversation_id}/reminder")
def trigger_reminder(conversation_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    agent = NDRRescueAgent()
    result = agent.send_reminder(db, conv)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@router.post("/conversations/{conversation_id}/voice-escalate")
def trigger_voice_escalation(conversation_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    shipment = db.get(Shipment, conv.shipment_id)
    if shipment is None:
        raise HTTPException(status_code=404, detail="Shipment not found")
    result = initiate_voice_escalation(db, conv, shipment)
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


@router.post("/sandbox/ndr", response_model=ConversationDetailOut)
async def create_sandbox_ndr_and_chat(
    body: CreateSandboxNdrRequest,
    db: Session = Depends(get_db),
) -> ConversationDetailOut:
    """Create a fresh sandbox NDR (remote TMS if key configured, else local realistic fallback) and open chat."""
    settings = get_settings()
    awb = f"DLVSBX{uuid.uuid4().hex[:8].upper()}"
    ndr_id = f"NDRSBX{uuid.uuid4().hex[:8].upper()}"
    remote_created = False
    api_key_override: Optional[str] = None
    source = "sandbox"

    if body.use_remote_tms and settings.tms_api_key:
        tms = TMSClient(api_key=settings.tms_api_key)
        try:
            remote = await tms.create_sandbox_ndr(
                reason_code=body.reason_code,
                language=body.language if body.language in ("en", "hi", "ta") else "en",
                customer_name=body.customer_name,
                api_key=settings.tms_api_key,
            )
            awb = remote.get("awb") or awb
            ndr_id = remote.get("ndr_id") or ndr_id
            api_key_override = settings.tms_api_key
            remote_created = True
            source = "tms_sandbox"
        except TMSError as exc:
            logger.warning("Remote POST /v1/sandbox/ndr failed (%s); falling back to local sandbox.", exc)

    shipment = Shipment(
        awb=awb,
        ndr_id=ndr_id,
        brand=body.brand,
        reason_code=body.reason_code,
        courier_remark={
            "CUSTOMER_NOT_REACHABLE": "Phone switched off, no answer at door",
            "ADDRESS_ISSUE": "Address incomplete, house number missing",
            "FUTURE_DELIVERY_REQUESTED": "Customer asked to come later",
            "COD_NOT_READY": "Customer did not have cash",
            "CUSTOMER_REFUSED": "Refused at door",
        }.get(body.reason_code, "Delivery failed"),
        attempt_no=1,
        attempted_at=datetime.now(timezone.utc).isoformat(),
        payment_mode="COD",
        cod_amount=body.cod_amount,
        customer_name=body.customer_name,
        customer_phone="9876543210",
        preferred_language=body.language,
        address_line1="12, MG Road",
        address_city=body.city,
        address_pincode=body.pincode,
        items=[{"sku": "SKU-SBX1", "name": "Wireless earbuds", "qty": 1}],
        tms_status="open",
        source=source,
    )
    db.add(shipment)
    db.commit()
    db.refresh(shipment)

    record_timeline_event(
        db,
        awb=shipment.awb,
        shipment_id=shipment.id,
        event_type="ndr_created",
        actor="tms" if remote_created else "system",
        summary=f"Created {'remote TMS ' if remote_created else 'local '}sandbox NDR ({body.reason_code}).",
        payload={"remote_created": remote_created, "language": body.language},
    )

    agent = NDRRescueAgent()
    conv, _ = agent.start_conversation(
        db,
        shipment,
        language=body.language,
        tms_api_key_override=api_key_override,
    )
    return _to_conversation_detail(db, conv)


@router.get("/pincodes/{pincode}")
async def check_pincode(pincode: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    tms = TMSClient()
    return await tms.check_pincode_serviceability(pincode, db=db)


@router.post("/tms/sync")
async def sync_from_tms(body: SyncTmsRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Poll paginated GET /v1/ndr from TMS and ingest new NDRs into local DB."""
    settings = get_settings()
    key = (body.tms_api_key or settings.tms_api_key or "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="Provide tms_api_key or configure TMS_API_KEY env var.")

    tms = TMSClient(api_key=key)
    try:
        items = await tms.list_all_ndrs(
            status=body.status, per_page=50, max_pages=body.max_pages, api_key=key
        )
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=f"TMS sync failed: {exc}")

    created_count = 0
    agent = NDRRescueAgent(tms_client=tms)
    for item in items:
        awb = item.get("awb")
        if not awb:
            continue
        existing = db.query(Shipment).filter(Shipment.awb == awb).first()
        if existing is not None:
            continue
        cust = item.get("customer") or {}
        addr = item.get("address") or {}
        s = Shipment(
            awb=awb,
            ndr_id=item.get("ndr_id"),
            brand=item.get("brand") or "Unknown",
            reason_code=item.get("reason_code") or "CUSTOMER_NOT_REACHABLE",
            courier_remark=item.get("courier_remark"),
            attempt_no=int(item.get("attempt_no") or 1),
            attempted_at=item.get("attempted_at"),
            payment_mode=str(item.get("payment_mode") or "COD"),
            cod_amount=float(item.get("cod_amount") or 0.0),
            customer_name=cust.get("name") or "Customer",
            customer_phone=cust.get("phone"),
            preferred_language=cust.get("preferred_language") or "en",
            address_line1=addr.get("line1"),
            address_city=addr.get("city"),
            address_pincode=addr.get("pincode"),
            items=item.get("items"),
            tms_status="open",
            source="tms",
        )
        db.add(s)
        db.commit()
        db.refresh(s)
        agent.start_conversation(db, s, language=s.preferred_language, tms_api_key_override=key)
        created_count += 1

    return {"fetched": len(items), "created": created_count}


# ---------- Brand Config (G2) ----------

def _ensure_brand_configs(db: Session) -> None:
    if db.query(BrandConfigModel).count() > 0:
        return
    defaults = load_brand_config_file()
    for brand_name, cfg in defaults.items():
        db.add(
            BrandConfigModel(
                brand=brand_name,
                tone=cfg.get("tone", "warm_helpful"),
                allowed_actions=cfg.get("allowed_actions", ["reattempt", "address_update", "prepaid", "rto"]),
                languages=cfg.get("languages", ["en", "hinglish", "hi", "ta"]),
                escalation_email=cfg.get("escalation_email", "support@dellivery.in"),
                custom_note=cfg.get("custom_note", ""),
            )
        )
    db.commit()


@router.get("/brands", response_model=List[BrandConfigOut])
def list_brands(db: Session = Depends(get_db)) -> List[BrandConfigOut]:
    _ensure_brand_configs(db)
    rows = db.query(BrandConfigModel).order_by(BrandConfigModel.brand.asc()).all()
    return [BrandConfigOut.model_validate(r) for r in rows]


@router.put("/brands/{brand_name}", response_model=BrandConfigOut)
def update_brand(
    brand_name: str,
    body: BrandConfigUpdate,
    db: Session = Depends(get_db),
) -> BrandConfigOut:
    _ensure_brand_configs(db)
    row = db.get(BrandConfigModel, brand_name)
    if row is None:
        row = BrandConfigModel(brand=brand_name)
        db.add(row)
    row.tone = body.tone
    row.allowed_actions = body.allowed_actions
    row.languages = body.languages
    row.escalation_email = body.escalation_email
    row.custom_note = body.custom_note
    db.commit()
    db.refresh(row)
    return BrandConfigOut.model_validate(row)
