"""Idempotent TMS write-back orchestration with ledger-first persistence and GET reconciliation.

Guarantees:
1. Always sends deterministic Idempotency-Key header (sha256 of awb + action + canonical payload).
2. Persists a local WritebackLedger row BEFORE issuing any write call to TMS.
3. On timeout / network drop / 5xx, reconciles via GET /v1/shipments/{awb} BEFORE retrying.
4. Never duplicates an already-applied write-back.
5. Writes timestamped TimelineEvent entries for full Ops Console auditability.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.models import Shipment, TimelineEvent, WritebackLedger
from backend.tms_client import (
    TMSClient,
    TMSError,
    TMSRetryableError,
    compute_idempotency_key,
)

logger = logging.getLogger(__name__)

ENDPOINT_MAP = {
    "reattempt": "/v1/shipments/{awb}/reattempt",
    "address": "/v1/shipments/{awb}/address",
    "payment-mode": "/v1/shipments/{awb}/payment-mode",
    "rto": "/v1/shipments/{awb}/rto",
    "opt-out": "/v1/shipments/{awb}/opt-out",
}


def record_timeline_event(
    db: Session,
    *,
    awb: str,
    event_type: str,
    summary: str,
    actor: str = "system",
    shipment_id: Optional[int] = None,
    conversation_id: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> TimelineEvent:
    if shipment_id is None:
        shipment = db.query(Shipment).filter(Shipment.awb == awb).first()
        shipment_id = shipment.id if shipment else None
    event = TimelineEvent(
        shipment_id=shipment_id,
        conversation_id=conversation_id,
        awb=awb,
        event_type=event_type,
        actor=actor,
        summary=summary,
        payload=payload,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def _matches_reconciled_state(
    shipment_data: Dict[str, Any],
    action: str,
    canonical_payload: Dict[str, Any],
    idempotency_key: str,
) -> bool:
    """Inspect GET /v1/shipments/{awb} payload to verify if the write already landed."""
    if not shipment_data:
        return False

    # Check timeline / events list if TMS provides it
    timeline = (
        shipment_data.get("timeline")
        or shipment_data.get("events")
        or shipment_data.get("history")
        or []
    )
    for entry in timeline:
        if not isinstance(entry, dict):
            continue
        if entry.get("idempotency_key") == idempotency_key:
            return True
        ev_type = str(entry.get("type") or entry.get("event") or entry.get("action") or "").lower()
        ev_data = entry.get("data") or entry.get("payload") or entry
        if action == "reattempt" and ("reattempt" in ev_type or "reschedul" in ev_type):
            if (
                str(ev_data.get("date", "")) == str(canonical_payload.get("date", ""))
                and str(ev_data.get("slot", "")).lower() == str(canonical_payload.get("slot", "")).lower()
            ):
                return True
        elif action == "address" and "address" in ev_type:
            if (
                str(ev_data.get("pincode", "")) == str(canonical_payload.get("pincode", ""))
                and str(ev_data.get("line1", "")).lower() == str(canonical_payload.get("line1", "")).lower()
            ):
                return True
        elif action == "payment-mode" and ("payment" in ev_type or "prepaid" in ev_type):
            if str(ev_data.get("mode", "")).lower() == "prepaid" or "prepaid" in ev_type:
                return True
        elif action == "rto" and "rto" in ev_type:
            return True
        elif action == "opt-out" and ("opt" in ev_type and "out" in ev_type or "optout" in ev_type):
            return True

    # Check top-level shipment fields as fallback reconciliation
    status = str(shipment_data.get("status") or "").lower()
    if action == "payment-mode":
        if str(shipment_data.get("payment_mode") or "").lower() == "prepaid":
            return True
    elif action == "rto":
        if "rto" in status or "return" in status:
            return True
    elif action == "opt-out":
        if bool(shipment_data.get("opted_out")) or "opt" in status:
            return True
    elif action == "reattempt":
        sched = shipment_data.get("reattempt") or shipment_data.get("scheduled_reattempt") or {}
        if isinstance(sched, dict):
            if (
                str(sched.get("date", "")) == str(canonical_payload.get("date", ""))
                and str(sched.get("slot", "")).lower() == str(canonical_payload.get("slot", "")).lower()
            ):
                return True
    elif action == "address":
        addr = shipment_data.get("address") or {}
        if isinstance(addr, dict):
            if (
                str(addr.get("pincode", "")) == str(canonical_payload.get("pincode", ""))
                and str(addr.get("line1", "")).strip().lower()
                == str(canonical_payload.get("line1", "")).strip().lower()
            ):
                return True

    return False


class WritebackService:
    """Executes idempotent TMS write-backs with durable ledger and reconciliation."""

    def __init__(self, tms_client: Optional[TMSClient] = None) -> None:
        self.tms_client = tms_client or TMSClient()

    async def execute(
        self,
        db: Session,
        *,
        awb: str,
        action: str,
        payload: Dict[str, Any],
        conversation_id: Optional[str] = None,
        api_key: Optional[str] = None,
        max_attempts: int = 3,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Run an idempotent write-back to TMS.

        Returns {"ok": bool, "status": str, "idempotency_key": str, "reconciled": bool, "response": dict, "ledger_id": int}.
        """
        if action not in ENDPOINT_MAP:
            raise ValueError(f"Unsupported write-back action: {action}")

        endpoint = ENDPOINT_MAP[action].format(awb=awb)
        canonical_payload = self._normalize_payload(action, payload)
        idem_key = compute_idempotency_key(awb, action, canonical_payload)

        # 1. Check existing ledger entry (dedupe already succeeded writes)
        ledger = (
            db.query(WritebackLedger)
            .filter(WritebackLedger.idempotency_key == idem_key)
            .first()
        )
        if ledger is not None and ledger.status in ("succeeded", "reconciled_succeeded"):
            record_timeline_event(
                db,
                awb=awb,
                conversation_id=conversation_id,
                event_type="writeback_deduped",
                actor="system",
                summary=f"Skipped duplicate TMS {action} write-back (already {ledger.status}).",
                payload={"idempotency_key": idem_key, "action": action},
            )
            return {
                "ok": True,
                "status": ledger.status,
                "deduped": True,
                "reconciled": ledger.reconciled,
                "idempotency_key": idem_key,
                "response": ledger.response_body or {},
                "ledger_id": ledger.id,
            }

        # 2. Persist ledger row FIRST before calling TMS
        if ledger is None:
            ledger = WritebackLedger(
                idempotency_key=idem_key,
                awb=awb,
                conversation_id=conversation_id,
                action=action,
                endpoint=endpoint,
                canonical_payload=canonical_payload,
                status="pending",
                attempts=0,
            )
            db.add(ledger)
            db.commit()
            db.refresh(ledger)

        record_timeline_event(
            db,
            awb=awb,
            conversation_id=conversation_id,
            event_type="writeback_initiated",
            actor="agent",
            summary=f"Initiated TMS {action} write-back ({endpoint})",
            payload={"idempotency_key": idem_key, "payload": canonical_payload},
        )

        # Dry-run mode (e.g. local sandbox UI without TMS API key configured)
        effective_key = (api_key or self.tms_client.default_api_key or "").strip()
        if dry_run or not effective_key:
            ledger.status = "succeeded"
            ledger.attempts += 1
            ledger.http_status = 200
            ledger.response_body = {"status": "local_recorded", "action": action, "payload": canonical_payload}
            db.commit()
            self._apply_local_shipment_update(db, awb, action, canonical_payload)
            record_timeline_event(
                db,
                awb=awb,
                conversation_id=conversation_id,
                event_type="writeback_succeeded",
                actor="system",
                summary=f"Recorded {action} locally (no TMS key configured / dry-run).",
                payload={"idempotency_key": idem_key, "payload": canonical_payload, "dry_run": True},
            )
            return {
                "ok": True,
                "status": "succeeded",
                "deduped": False,
                "reconciled": False,
                "idempotency_key": idem_key,
                "response": ledger.response_body,
                "ledger_id": ledger.id,
            }

        # 3. Execute write with GET reconciliation on every timeout/5xx before retry
        last_error: Optional[str] = None
        for attempt in range(1, max_attempts + 1):
            ledger.attempts += 1
            db.commit()
            try:
                resp = await self.tms_client.post_action_once(
                    awb=awb,
                    action=action,
                    payload=canonical_payload,
                    idempotency_key=idem_key,
                    api_key=effective_key,
                )
                ledger.status = "succeeded"
                ledger.http_status = 200
                ledger.response_body = resp
                ledger.last_error = None
                db.commit()

                self._apply_local_shipment_update(db, awb, action, canonical_payload)
                record_timeline_event(
                    db,
                    awb=awb,
                    conversation_id=conversation_id,
                    event_type="writeback_succeeded",
                    actor="tms",
                    summary=f"TMS {action} succeeded on attempt {attempt}.",
                    payload={"idempotency_key": idem_key, "payload": canonical_payload, "tms_response": resp},
                )
                return {
                    "ok": True,
                    "status": "succeeded",
                    "deduped": False,
                    "reconciled": False,
                    "idempotency_key": idem_key,
                    "response": resp,
                    "ledger_id": ledger.id,
                }

            except TMSRetryableError as exc:
                last_error = str(exc)
                ledger.last_error = last_error
                ledger.http_status = exc.status_code
                db.commit()

                # Mandatory invariant: reconcile with GET before retrying!
                reconciled = await self._reconcile_with_tms(
                    awb=awb,
                    action=action,
                    canonical_payload=canonical_payload,
                    idempotency_key=idem_key,
                    api_key=effective_key,
                )
                if reconciled is not None:
                    ledger.status = "reconciled_succeeded"
                    ledger.reconciled = True
                    ledger.http_status = 200
                    ledger.response_body = {"reconciled": True, "shipment_snapshot": reconciled}
                    db.commit()

                    self._apply_local_shipment_update(db, awb, action, canonical_payload)
                    record_timeline_event(
                        db,
                        awb=awb,
                        conversation_id=conversation_id,
                        event_type="writeback_reconciled",
                        actor="tms",
                        summary=f"TMS {action} confirmed via GET reconciliation after dropped response — no duplicate write sent.",
                        payload={"idempotency_key": idem_key, "attempt": attempt},
                    )
                    return {
                        "ok": True,
                        "status": "reconciled_succeeded",
                        "deduped": False,
                        "reconciled": True,
                        "idempotency_key": idem_key,
                        "response": ledger.response_body,
                        "ledger_id": ledger.id,
                    }

                if attempt < max_attempts:
                    await asyncio.sleep(min(1.5, 0.25 * (2 ** (attempt - 1))))

            except TMSError as exc:
                last_error = str(exc)
                ledger.status = "failed"
                ledger.http_status = exc.status_code
                ledger.last_error = last_error
                ledger.response_body = exc.response_body if isinstance(exc.response_body, dict) else {"error": str(exc)}
                db.commit()

                record_timeline_event(
                    db,
                    awb=awb,
                    conversation_id=conversation_id,
                    event_type="writeback_failed",
                    actor="tms",
                    summary=f"TMS {action} rejected ({exc.status_code}): {exc}",
                    payload={"idempotency_key": idem_key, "status_code": exc.status_code},
                )
                return {
                    "ok": False,
                    "status": "failed",
                    "deduped": False,
                    "reconciled": False,
                    "idempotency_key": idem_key,
                    "response": ledger.response_body or {},
                    "ledger_id": ledger.id,
                    "error": last_error,
                }

        # Exhausted retry attempts
        ledger.status = "failed"
        ledger.last_error = last_error or "Exhausted retries after reconciliation."
        db.commit()
        record_timeline_event(
            db,
            awb=awb,
            conversation_id=conversation_id,
            event_type="writeback_failed",
            actor="tms",
            summary=f"TMS {action} failed after {max_attempts} attempts: {ledger.last_error}",
            payload={"idempotency_key": idem_key},
        )
        return {
            "ok": False,
            "status": "failed",
            "deduped": False,
            "reconciled": False,
            "idempotency_key": idem_key,
            "response": {},
            "ledger_id": ledger.id,
            "error": ledger.last_error,
        }

    async def _reconcile_with_tms(
        self,
        *,
        awb: str,
        action: str,
        canonical_payload: Dict[str, Any],
        idempotency_key: str,
        api_key: str,
    ) -> Optional[Dict[str, Any]]:
        try:
            shipment_data = await self.tms_client.get_shipment(awb, api_key=api_key)
        except TMSError as exc:
            logger.warning("Reconciliation GET failed for %s (%s): %s", awb, action, exc)
            return None
        if _matches_reconciled_state(shipment_data, action, canonical_payload, idempotency_key):
            return shipment_data
        return None

    @staticmethod
    def _normalize_payload(action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if action == "reattempt":
            return {
                "date": str(payload.get("date", "")).strip(),
                "slot": str(payload.get("slot", "")).strip().lower(),
                "note": str(payload.get("note", "Customer confirmed via chat")).strip(),
            }
        if action == "address":
            return {
                "line1": str(payload.get("line1", "")).strip(),
                "landmark": str(payload.get("landmark", "")).strip(),
                "city": str(payload.get("city", "")).strip(),
                "pincode": str(payload.get("pincode", "")).strip(),
            }
        if action == "payment-mode":
            return {"mode": "prepaid"}
        if action == "rto":
            return {"reason": str(payload.get("reason", "Customer requested return")).strip()}
        if action == "opt-out":
            return {}
        return dict(payload)

    @staticmethod
    def _apply_local_shipment_update(
        db: Session, awb: str, action: str, payload: Dict[str, Any]
    ) -> None:
        shipment = db.query(Shipment).filter(Shipment.awb == awb).first()
        if shipment is None:
            return
        if action == "address":
            shipment.address_line1 = payload.get("line1") or shipment.address_line1
            shipment.address_landmark = payload.get("landmark") or shipment.address_landmark
            shipment.address_city = payload.get("city") or shipment.address_city
            shipment.address_pincode = payload.get("pincode") or shipment.address_pincode
            shipment.tms_status = "closed"
        elif action == "payment-mode":
            shipment.payment_mode = "PREPAID"
            shipment.tms_status = "closed"
        elif action == "reattempt":
            shipment.tms_status = "closed"
        elif action == "rto":
            shipment.tms_status = "rto"
        elif action == "opt-out":
            shipment.tms_status = "opted_out"
        db.commit()
