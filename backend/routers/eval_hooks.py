"""Exact evaluation hooks gated behind ENABLE_EVAL_HOOKS.

Contract from GEMINI.md:
- POST /api/eval/conversations with {"awb", "tms_api_key"} -> {"conversation_id", "messages": [{"text"}]}
- POST /api/eval/conversations/{id}/messages with {"text"} -> {"messages": [{"text"}]}
  (awaits all actions including TMS write-back before returning).
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.agent import NDRRescueAgent
from backend.config import get_settings
from backend.database import get_db
from backend.models import Conversation, Shipment
from backend.schemas import (
    EvalCreateConversationRequest,
    EvalCreateConversationResponse,
    EvalMessageItem,
    EvalSendMessageRequest,
    EvalSendMessageResponse,
)
from backend.tms_client import TMSClient, TMSError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/eval", tags=["eval"])


def _require_eval_hooks() -> None:
    if not get_settings().enable_eval_hooks:
        raise HTTPException(status_code=404, detail="Evaluation hooks are disabled.")


def _upsert_shipment_from_tms(db: Session, awb: str, payload: Dict[str, Any]) -> Shipment:
    shipment = db.query(Shipment).filter(Shipment.awb == awb).first()

    # Handle both GET /v1/shipments/{awb} and GET /v1/ndr?awb=... shapes
    customer = payload.get("customer") if isinstance(payload.get("customer"), dict) else {}
    address = payload.get("address") if isinstance(payload.get("address"), dict) else {}
    ndr_block = payload.get("ndr") if isinstance(payload.get("ndr"), dict) else {}

    reason_code = (
        payload.get("reason_code")
        or ndr_block.get("reason_code")
        or "CUSTOMER_NOT_REACHABLE"
    )
    courier_remark = payload.get("courier_remark") or ndr_block.get("courier_remark")
    brand = payload.get("brand") or ndr_block.get("brand") or "Unknown"
    cod_amount = float(payload.get("cod_amount") or ndr_block.get("cod_amount") or 0.0)
    payment_mode = str(payload.get("payment_mode") or "COD").upper()
    pref_lang = (
        customer.get("preferred_language")
        or payload.get("preferred_language")
        or payload.get("language")
        or "en"
    )
    if pref_lang not in ("en", "hinglish", "hi", "ta"):
        pref_lang = "en"

    cust_name = customer.get("name") or payload.get("customer_name") or "Customer"
    cust_phone = customer.get("phone") or payload.get("customer_phone")
    cust_email = customer.get("email") or payload.get("customer_email")

    if shipment is None:
        shipment = Shipment(
            awb=awb,
            ndr_id=payload.get("ndr_id") or ndr_block.get("ndr_id"),
            brand=brand,
            reason_code=reason_code,
            courier_remark=courier_remark,
            attempt_no=int(payload.get("attempt_no") or ndr_block.get("attempt_no") or 1),
            attempted_at=payload.get("attempted_at") or ndr_block.get("attempted_at"),
            payment_mode=payment_mode,
            cod_amount=cod_amount,
            customer_name=cust_name,
            customer_phone=cust_phone,
            customer_email=cust_email,
            preferred_language=pref_lang,
            address_line1=address.get("line1") or payload.get("address_line1"),
            address_landmark=address.get("landmark"),
            address_city=address.get("city") or payload.get("city"),
            address_pincode=address.get("pincode") or payload.get("pincode"),
            items=payload.get("items"),
            tms_status=str(payload.get("status") or "open"),
            source="eval",
        )
        db.add(shipment)
    else:
        shipment.reason_code = reason_code
        shipment.courier_remark = courier_remark or shipment.courier_remark
        shipment.brand = brand or shipment.brand
        shipment.cod_amount = cod_amount or shipment.cod_amount
        shipment.payment_mode = payment_mode
        shipment.customer_name = cust_name
        shipment.customer_phone = cust_phone or shipment.customer_phone
        shipment.preferred_language = pref_lang
        shipment.address_line1 = address.get("line1") or shipment.address_line1
        shipment.address_city = address.get("city") or shipment.address_city
        shipment.address_pincode = address.get("pincode") or shipment.address_pincode

    db.commit()
    db.refresh(shipment)
    return shipment


@router.post("/conversations", response_model=EvalCreateConversationResponse)
async def eval_create_conversation(
    body: EvalCreateConversationRequest,
    db: Session = Depends(get_db),
    _guard: None = Depends(_require_eval_hooks),
) -> EvalCreateConversationResponse:
    """Create a conversation for an AWB using the caller's tms_api_key."""
    tms = TMSClient(api_key=body.tms_api_key)
    payload: Dict[str, Any] = {}

    try:
        payload = await tms.get_shipment(body.awb, api_key=body.tms_api_key)
    except TMSError as exc:
        logger.warning("eval get_shipment failed for %s (%s); trying /v1/ndr?awb=", body.awb, exc)
        try:
            ndr_page = await tms.list_ndr_page(status=None, awb=body.awb, api_key=body.tms_api_key)
            items = ndr_page.get("items") or ndr_page.get("data") or []
            if items:
                payload = items[0]
            else:
                raise HTTPException(status_code=502, detail=f"Shipment {body.awb} not found in TMS.")
        except TMSError as ndr_exc:
            raise HTTPException(status_code=502, detail=f"TMS lookup failed for {body.awb}: {ndr_exc}")

    # Enrich with NDR details if shipment response lacks reason_code
    if not payload.get("reason_code"):
        try:
            ndr_page = await tms.list_ndr_page(status=None, awb=body.awb, api_key=body.tms_api_key)
            items = ndr_page.get("items") or ndr_page.get("data") or []
            if items and isinstance(items[0], dict):
                merged = dict(items[0])
                merged.update({k: v for k, v in payload.items() if v is not None})
                payload = merged
        except TMSError:
            pass

    shipment = _upsert_shipment_from_tms(db, body.awb, payload)
    agent = NDRRescueAgent(tms_client=tms)
    conv, opening_msg = agent.start_conversation(
        db,
        shipment,
        language=shipment.preferred_language,
        tms_api_key_override=body.tms_api_key,
    )
    return EvalCreateConversationResponse(
        conversation_id=conv.id,
        messages=[EvalMessageItem(text=opening_msg.text)],
    )


@router.post("/conversations/{conversation_id}/messages", response_model=EvalSendMessageResponse)
async def eval_send_message(
    conversation_id: str,
    body: EvalSendMessageRequest,
    db: Session = Depends(get_db),
    _guard: None = Depends(_require_eval_hooks),
) -> EvalSendMessageResponse:
    """Process a customer message synchronously, awaiting all TMS write-backs before returning."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail=f"Conversation {conversation_id} not found.")

    tms = TMSClient(api_key=conv.tms_api_key_override or get_settings().tms_api_key)
    agent = NDRRescueAgent(tms_client=tms)
    replies = await agent.handle_customer_message(
        db,
        conv,
        body.text,
        dry_run_writeback=False,
    )
    return EvalSendMessageResponse(messages=[EvalMessageItem(text=t) for t in replies])
