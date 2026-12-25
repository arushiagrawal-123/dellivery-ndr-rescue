"""Outbound voice call escalation stub (Twilio-ready + simulated live status/log).

Triggered when a customer does not reply after the single polite chat reminder.
Never calls opted-out customers!
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict

from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models import Conversation, Shipment, VoiceCallLog
from backend.safety import mask_phone_display
from backend.services.writeback import record_timeline_event

logger = logging.getLogger(__name__)

VOICE_SCRIPTS: Dict[str, str] = {
    "en": (
        "Hello, this is Dellivery calling about your {brand} order ({awb}). "
        "Our delivery attempt could not be completed. Press 1 to reschedule delivery, "
        "2 to speak with our support desk, or 9 to opt out of calls and messages."
    ),
    "hinglish": (
        "Namaste, main Dellivery se aapke {brand} order ({awb}) ke baare mein baat kar raha hoon. "
        "Delivery complete nahi ho paayi. Reschedule ke liye 1 dabayein, support desk ke liye 2, "
        "ya opt-out ke liye 9 dabayein."
    ),
    "hi": (
        "नमस्ते, मैं डेलीवरी से आपके {brand} ऑर्डर ({awb}) के संबंध में बोल रहा हूँ। "
        "डिलीवरी पूरी नहीं हो सकी। री-शेड्यूल के लिए 1 दबाएं, सहायता के लिए 2, या बंद करने के लिए 9 दबाएं।"
    ),
    "ta": (
        "வணக்கம், உங்கள் {brand} ஆர்டர் ({awb}) தொடர்பாக Dellivery இலிருந்து பேசுகிறோம். "
        "மறு-டெலிவரிக்கு 1, உதவிக்கு 2, அல்லது அழைப்புகளை நிறுத்த 9 ஐ அழுத்தவும்."
    ),
}


def initiate_voice_escalation(db: Session, conversation: Conversation, shipment: Shipment) -> Dict[str, Any]:
    """Create a Twilio-ready outbound voice call escalation log (simulated when Twilio env vars unset)."""
    if conversation.opted_out:
        return {
            "ok": False,
            "reason": "Customer has opted out; voice escalation blocked by legal policy.",
        }
    blocked = ("escalated", "opted_out", "resolved", "closed", "rto", "closed_politely")
    if conversation.status in blocked:
        return {
            "ok": False,
            "reason": f"Cannot queue voice call when conversation status is '{conversation.status}'.",
        }
    if (shipment.tms_status or "").lower() in blocked:
        return {
            "ok": False,
            "reason": f"Cannot queue voice call when shipment status is '{shipment.tms_status}'.",
        }

    settings = get_settings()
    lang = conversation.language if conversation.language in VOICE_SCRIPTS else "en"
    script = VOICE_SCRIPTS[lang].format(brand=shipment.brand, awb=shipment.awb)

    twilio_configured = bool(
        settings.voice_escalation_enabled
        and settings.twilio_account_sid
        and settings.twilio_auth_token
        and settings.twilio_from_number
        and shipment.customer_phone
    )
    provider = "twilio" if twilio_configured else "simulated"
    call_sid = f"{'CA' if provider == 'twilio' else 'SIM'}{uuid.uuid4().hex[:18].upper()}"
    status = "initiated" if provider == "twilio" else "simulated_ringing"

    # Log strictly masked phone number (zero PII in logs)
    logger.info(
        "Voice escalation %s (%s) for awb=%s phone=%s lang=%s",
        call_sid,
        provider,
        shipment.awb,
        mask_phone_display(shipment.customer_phone),
        lang,
    )

    log_entry = VoiceCallLog(
        conversation_id=conversation.id,
        awb=shipment.awb,
        call_sid=call_sid,
        provider=provider,
        language=lang,
        status=status,
        script_preview=script,
        metadata_json={
            "phone_masked": mask_phone_display(shipment.customer_phone),
            "twilio_configured": twilio_configured,
            "reminder_sent": conversation.reminder_sent,
        },
    )
    db.add(log_entry)
    conversation.status = "escalated"
    db.commit()
    db.refresh(log_entry)

    record_timeline_event(
        db,
        awb=shipment.awb,
        conversation_id=conversation.id,
        event_type="voice_escalation",
        actor="system",
        summary=f"Outbound voice escalation ({provider}) queued — SID {call_sid}.",
        payload={
            "call_sid": call_sid,
            "provider": provider,
            "status": status,
            "language": lang,
        },
    )

    return {
        "ok": True,
        "call_sid": call_sid,
        "provider": provider,
        "status": status,
        "language": lang,
        "script_preview": script,
        "id": log_entry.id,
    }
