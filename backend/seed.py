"""Seed script loading realistic NDRs and conversations from data/ into the local DB.

Run: python -m backend.seed
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from backend.agent import NDRRescueAgent, load_brand_config_file
from backend.config import PROJECT_ROOT
from backend.database import SessionLocal, init_db
from backend.date_utils import today_ist
from backend.models import BrandConfigModel, Conversation, Shipment
from backend.services.voice_stub import initiate_voice_escalation
from backend.services.writeback import record_timeline_event

NDR_FILE = PROJECT_ROOT / "data" / "ndr_events.jsonl"
CONV_FILE = PROJECT_ROOT / "data" / "sample_conversations.jsonl"


def _load_jsonl(path: Path, limit: int | None = None) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
            if limit is not None and len(rows) >= limit:
                break
    return rows


def seed_brands(db: Session) -> None:
    defaults = load_brand_config_file()
    for brand_name, cfg in defaults.items():
        if db.get(BrandConfigModel, brand_name) is None:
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


async def _seed_async(db: Session, limit: int = 24) -> int:
    seed_brands(db)

    if not NDR_FILE.exists() or not CONV_FILE.exists():
        print("Data files not found in data/. Skipping seed.")
        return 0

    ndrs = _load_jsonl(NDR_FILE, limit=120)
    convs = _load_jsonl(CONV_FILE, limit=100)

    # Pick a balanced mix of actions, languages, and reasons
    picked: List[Dict[str, Any]] = []
    seen_buckets: Dict[str, int] = {}
    for c in convs:
        action = c["gold"]["action"]
        if seen_buckets.get(action, 0) < 3 or len(picked) < limit:
            if seen_buckets.get(action, 0) < 4:
                picked.append(c)
                seen_buckets[action] = seen_buckets.get(action, 0) + 1
        if len(picked) >= limit:
            break

    # Use a deterministic non-Sunday reference date (e.g. today_ist, or shift back if Sun)
    ref_today = today_ist()
    if ref_today.weekday() == 6:
        ref_today = ref_today - timedelta(days=1)

    agent = NDRRescueAgent(use_llm=False)
    seeded_count = 0

    for idx, sample in enumerate(picked):
        ndr = ndrs[idx % len(ndrs)]
        awb = f"DLVSEED{1000 + idx}"
        if db.query(Shipment).filter(Shipment.awb == awb).first() is not None:
            continue

        shipment = Shipment(
            awb=awb,
            ndr_id=ndr.get("ndr_id"),
            brand=sample.get("brand") or ndr.get("brand") or "boAt",
            reason_code=sample["reason_code"],
            courier_remark=ndr.get("courier_remark") if ndr.get("reason_code") == sample["reason_code"] else {
                "CUSTOMER_NOT_REACHABLE": "Phone switched off, no answer at door",
                "ADDRESS_ISSUE": "Address incomplete, house number missing",
                "FUTURE_DELIVERY_REQUESTED": "Customer asked to come later",
                "COD_NOT_READY": "Customer did not have cash",
                "CUSTOMER_REFUSED": "Customer says not ordered",
            }.get(sample["reason_code"], "Delivery failed"),
            attempt_no=int(ndr.get("attempt_no", 1)),
            attempted_at=ndr.get("attempted_at"),
            payment_mode="COD",
            cod_amount=float(ndr.get("cod_amount", 699)),
            customer_name=ndr["customer"]["name"],
            customer_phone=ndr["customer"]["phone"],
            preferred_language=sample["language"],
            address_line1=ndr["address"]["line1"],
            address_city=sample.get("city") or ndr["address"]["city"],
            address_pincode=ndr["address"]["pincode"],
            items=ndr.get("items"),
            tms_status="open",
            source="seed",
        )
        db.add(shipment)
        db.commit()
        db.refresh(shipment)

        conv, _ = agent.start_conversation(
            db,
            shipment,
            language=sample["language"],
            conversation_id=f"seed_{sample['conversation_id'].lower()}",
        )

        # Backdate created_at realistically so TTR metrics look authentic
        created_ago_mins = 20 + (idx * 7) % 160
        conv.created_at = datetime.now(timezone.utc) - timedelta(minutes=created_ago_mins)
        db.commit()

        turns = sample.get("customer_turns", [])
        if turns:
            for turn in turns:
                await agent.handle_customer_message(
                    db,
                    conv,
                    turn,
                    reference_today=ref_today,
                    dry_run_writeback=True,
                )
        else:
            # No-reply scenario: send one reminder, and escalate the first one to voice stub
            agent.send_reminder(db, conv)
            if idx % 3 == 0:
                initiate_voice_escalation(db, conv, shipment)

        # Spread realistic estimated Gemini cost (e.g. ₹0.04–₹0.14 per conv) for ops economics preview
        conv.total_prompt_tokens = 240 + len(turns) * 180
        conv.total_completion_tokens = 55 + len(turns) * 45
        conv.estimated_cost_inr = round(
            (conv.total_prompt_tokens * 12.6 + conv.total_completion_tokens * 50.4) / 1_000_000.0,
            6,
        )
        if conv.resolved_at:
            resolved_mins = min(created_ago_mins - 2, 4 + (idx * 5) % 42)
            conv.resolved_at = conv.created_at + timedelta(minutes=max(1, resolved_mins))
        else:
            record_timeline_event(
                db,
                awb=shipment.awb,
                conversation_id=conv.id,
                event_type="awaiting_customer",
                actor="system",
                summary="Waiting for customer response / ops desk visibility.",
            )
        db.commit()
        seeded_count += 1

    return seeded_count


def seed_database(db: Session, limit: int = 24) -> int:
    return asyncio.run(_seed_async(db, limit=limit))


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    init_db()
    db = SessionLocal()
    try:
        count = seed_database(db, limit=24)
        total = db.query(Conversation).count()
        print(f"Seeded {count} new conversations (total in DB: {total}).")
    finally:
        db.close()


if __name__ == "__main__":
    main()
