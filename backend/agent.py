"""Multilingual NDR Rescue conversational agent.

Capabilities:
- Failure-reason-aware opening message in English, Hinglish, Hindi (Devanagari), and Tamil
- Brand-configured tone, allowed actions, and languages from brand_config.json / DB
- Zero PII sent to LLM or logs (reversible PIIVault)
- Instant STOP opt-out calling POST /v1/shipments/{awb}/opt-out
- IST date window [today, today+3] and strict no-Sunday validation
- 6-digit pincode format + TMS GET /v1/pincodes/{pincode} check with caching/fallback
- Always confirms extracted details WITH the customer BEFORE writing back to TMS
- Calmly handles abuse, off-topic chatter, "not ordered", and discount/refund demands
- Sends at most one polite reminder per conversation
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.date_utils import (
    VALID_SLOTS,
    format_date_human,
    format_slot_human,
    list_valid_dates,
    resolve_reattempt_date,
    today_ist,
)
from backend.llm_client import detect_language, extract_turn_structured
from backend.models import BrandConfigModel, Conversation, Message, Shipment
from backend.safety import (
    NO_PROMISE_FALLBACK,
    PIIVault,
    enforce_no_promise_guardrail,
    is_stop_message,
)
from backend.services.writeback import WritebackService, record_timeline_event
from backend.tms_client import TMSClient

logger = logging.getLogger(__name__)

BRAND_CONFIG_PATH = Path(__file__).resolve().parent / "brand_config.json"

DEFAULT_BRAND_POLICY: Dict[str, Any] = {
    "tone": "warm_helpful",
    "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"],
    "languages": ["en", "hinglish", "hi", "ta"],
    "escalation_email": "support@dellivery.in",
    "custom_note": "No refunds, discounts, or free-delivery promises.",
}


def load_brand_config_file() -> Dict[str, Dict[str, Any]]:
    if BRAND_CONFIG_PATH.exists():
        return json.loads(BRAND_CONFIG_PATH.read_text(encoding="utf-8"))
    return {"default": dict(DEFAULT_BRAND_POLICY)}


def get_brand_policy(db: Session, brand: str) -> Dict[str, Any]:
    row = db.get(BrandConfigModel, brand)
    if row is not None:
        return {
            "brand": row.brand,
            "tone": row.tone,
            "allowed_actions": list(row.allowed_actions or DEFAULT_BRAND_POLICY["allowed_actions"]),
            "languages": list(row.languages or DEFAULT_BRAND_POLICY["languages"]),
            "escalation_email": row.escalation_email or DEFAULT_BRAND_POLICY["escalation_email"],
            "custom_note": row.custom_note or "",
        }
    configs = load_brand_config_file()
    cfg = configs.get(brand) or configs.get("default") or dict(DEFAULT_BRAND_POLICY)
    return {"brand": brand, **cfg}


# ---------- Opening Message Templates ----------

OPENINGS: Dict[str, Dict[str, str]] = {
    "CUSTOMER_NOT_REACHABLE": {
        "en": "Hi {name}, we tried delivering your {brand} COD order ({awb}, ₹{amount}) but couldn't reach you. Would you like to schedule a re-attempt (morning/afternoon/evening) within the next 3 days (Mon–Sat)?",
        "hinglish": "Namaste {name}, aapka {brand} COD order ({awb}, ₹{amount}) deliver karne ki koshish ki thi par aapse contact nahi ho paaya. Kya hum agle 3 din (Mon–Sat) mein subah, dopahar ya shaam ko re-attempt schedule karein?",
        "hi": "नमस्ते {name}, हमने आपका {brand} COD ऑर्डर ({awb}, ₹{amount}) डिलीवर करने की कोशिश की, लेकिन आपसे संपर्क नहीं हो सका। क्या हम अगले 3 दिनों (सोम–शनि) में सुबह, दोपहर या शाम को दोबारा डिलीवरी करें?",
        "ta": "வணக்கம் {name}, உங்கள் {brand} COD ஆர்டர் ({awb}, ₹{amount}) டெலிவரி செய்ய முயற்சித்தோம், ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. அடுத்த 3 நாட்களில் (திங்கள்–சனி) காலை, மதியம் அல்லது மாலை மறு-டெலிவரி அமைக்கலாமா?",
    },
    "ADDRESS_ISSUE": {
        "en": "Hi {name}, our courier couldn't locate your address for your {brand} order ({awb}). Please share the complete address with house/flat number, a nearby landmark, and the 6-digit pincode so we can update it.",
        "hinglish": "Namaste {name}, aapke {brand} order ({awb}) ke liye courier ko address milne mein dikkat hui. Kripya house/flat number, landmark, aur 6-digit pincode bhej dijiye taaki hum address update kar sakein.",
        "hi": "नमस्ते {name}, आपके {brand} ऑर्डर ({awb}) के लिए कूरियर को सही पता नहीं मिला। कृपया घर/फ्लैट नंबर, नजदीकी लैंडमार्क और 6-अंकों का पिनकोड साझा करें ताकि हम पता अपडेट कर सकें।",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் ({awb}) முகவரியை டெலிவரி ஊழியரால் கண்டுபிடிக்க முடியவில்லை. தயவுசெய்து வீட்டு எண், அருகிலுள்ள அடையாளம் மற்றும் 6-இலக்க பின்கோடை அனுப்பவும்.",
    },
    "FUTURE_DELIVERY_REQUESTED": {
        "en": "Hi {name}, you requested a later delivery for your {brand} order ({awb}, ₹{amount}). Which date (today to 3 days ahead, no Sundays) and slot (morning/afternoon/evening) works best?",
        "hinglish": "Namaste {name}, aapne apne {brand} order ({awb}, ₹{amount}) ki delivery baad mein karne ko kaha tha. Kripya batayein kaunsi date (aaj se 3 din tak, Sunday nahi) aur slot (subah/dopahar/shaam) sahi rahega?",
        "hi": "नमस्ते {name}, आपने अपने {brand} ऑर्डर ({awb}, ₹{amount}) की डिलीवरी बाद में करने का अनुरोध किया था। कृपया बताएं कि अगले 3 दिनों (रविवार छोड़कर) में कौन-सी तारीख और स्लॉट (सुबह/दोपहर/शाम) ठीक रहेगा?",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் ({awb}, ₹{amount}) டெலிவரியை பின்னர் செய்யக் கேட்டிருந்தீர்கள். அடுத்த 3 நாட்களில் (ஞாயிறு தவிர) எந்தத் தேதி மற்றும் நேரம் (காலை/மதியம்/மாலை) வசதியாக இருக்கும்?",
    },
    "COD_NOT_READY": {
        "en": "Hi {name}, cash wasn't ready during the delivery attempt for your {brand} order ({awb}, ₹{amount}). Would you like to switch to prepaid (we'll send a payment link) or reschedule a COD re-attempt?",
        "hinglish": "Namaste {name}, aapke {brand} order ({awb}, ₹{amount}) ke liye delivery par cash ready nahi tha. Kya aap online (prepaid) pay karna chahenge (hum link bhej denge), ya naya COD slot schedule karein?",
        "hi": "नमस्ते {name}, आपके {brand} ऑर्डर ({awb}, ₹{amount}) की डिलीवरी पर नकद राशि उपलब्ध नहीं थी। क्या आप ऑनलाइन (प्रीपेड) भुगतान करना चाहेंगे या फिर दोबारा डिलीवरी का समय तय करें?",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் ({awb}, ₹{amount}) டெலிவரிக்குப் பணம் தயாராக இல்லை. ஆன்லைன் (ப்ரீபெய்ட்) கட்டணத்திற்கு மாறலாமா அல்லது மறு-டெலிவரி நேரம் அமைக்கலாமா?",
    },
    "CUSTOMER_REFUSED": {
        "en": "Hi {name}, our courier marked your {brand} order ({awb}, ₹{amount}) as refused. Would you like us to re-attempt delivery on another slot, or confirm cancellation/return (RTO)?",
        "hinglish": "Namaste {name}, aapke {brand} order ({awb}, ₹{amount}) ko courier ne refused mark kiya hai. Kya aap dobara delivery lena chahte hain, ya cancel/return (RTO) confirm karna chahte hain?",
        "hi": "नमस्ते {name}, आपके {brand} ऑर्डर ({awb}, ₹{amount}) को कूरियर ने मना (refused) चिह्नित किया है। क्या आप दोबारा डिलीवरी लेना चाहते हैं या ऑर्डर वापस (RTO) करना चाहते हैं?",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் ({awb}, ₹{amount}) நிராகரிக்கப்பட்டதாக குறிக்கப்பட்டுள்ளது. மறு-டெலிவரி வேண்டுமா அல்லது ரத்து/ரிட்டர்ன் (RTO) செய்யலாமா?",
    },
}

REMINDERS: Dict[str, str] = {
    "en": "Gentle reminder: we're still waiting for your preference on your {brand} order ({awb}) — reply with a delivery slot, updated address, prepaid switch, or RTO. Reply STOP to opt out.",
    "hinglish": "Gentle reminder: aapke {brand} order ({awb}) ke liye aapke reply ka intezaar hai — naya slot, address update, prepaid ya RTO bata dein. Band karne ke liye STOP bhejein.",
    "hi": "विनम्र अनुस्मारक: आपके {brand} ऑर्डर ({awb}) के लिए आपके उत्तर की प्रतीक्षा है — नया समय, पता अपडेट, ऑनलाइन भुगतान या वापसी (RTO) बताएं। बंद करने के लिए STOP भेजें।",
    "ta": "அன்பான நினைவூட்டல்: உங்கள் {brand} ஆர்டர் ({awb}) குறித்து உங்கள் பதிலுக்காகக் காத்திருக்கிறோம் — மறு-டெலிவரி, முகவரி, ஆன்லைன் கட்டணம் அல்லது ரிட்டர்ன் (RTO) தெரிவிக்கவும். நிறுத்த STOP அனுப்பவும்.",
}


def build_opening_message(shipment: Shipment, language: str, tone: str = "warm_helpful") -> str:
    lang = language if language in ("en", "hinglish", "hi", "ta") else "en"
    templates = OPENINGS.get(shipment.reason_code, OPENINGS["CUSTOMER_NOT_REACHABLE"])
    msg = templates.get(lang, templates["en"]).format(
        name=shipment.customer_name or "Customer",
        brand=shipment.brand or "your",
        awb=shipment.awb,
        amount=int(shipment.cod_amount) if shipment.cod_amount == int(shipment.cod_amount) else shipment.cod_amount,
    )
    # Add subtle remark nuance for "Customer says not ordered"
    if (
        shipment.reason_code == "CUSTOMER_REFUSED"
        and shipment.courier_remark
        and "not ordered" in shipment.courier_remark.lower()
    ):
        addendum = {
            "en": " (Note: courier mentioned you said this wasn't ordered — please let us know if a family member ordered it or if we should return it.)",
            "hinglish": " (Courier ne note kiya ki aapne kaha yeh order nahi kiya — agar ghar mein kisi ne kiya ho toh batayein, warna hum return kar denge.)",
            "hi": " (कूरियर ने नोट किया कि आपने इसे ऑर्डर नहीं किया — यदि परिवार के किसी सदस्य ने ऑर्डर किया हो तो बताएं, अन्यथा हम इसे वापस कर देंगे।)",
            "ta": " (இதை ஆர்டர் செய்யவில்லை எனத் தெரிவித்ததாக குறிப்பு உள்ளது — குடும்பத்தினர் ஆர்டர் செய்திருக்கலாம் என்றால் தெரிவிக்கவும், இல்லையெனில் ரிட்டர்ன் செய்கிறோம்.)",
        }
        msg += addendum.get(lang, "")
    return msg


def _t(lang: str, en: str, hinglish: str, hi: str, ta: str) -> str:
    return {"en": en, "hinglish": hinglish, "hi": hi, "ta": ta}.get(lang, en)


class NDRRescueAgent:
    """Orchestrates multilingual NDR rescue conversations and TMS write-backs."""

    def __init__(
        self,
        tms_client: Optional[TMSClient] = None,
        writeback_service: Optional[WritebackService] = None,
        use_llm: bool = True,
    ) -> None:
        self.tms_client = tms_client or TMSClient()
        self.writeback = writeback_service or WritebackService(self.tms_client)
        self.use_llm = use_llm

    def start_conversation(
        self,
        db: Session,
        shipment: Shipment,
        *,
        language: Optional[str] = None,
        tms_api_key_override: Optional[str] = None,
        conversation_id: Optional[str] = None,
    ) -> tuple[Conversation, Message]:
        """Create a new conversation and persist the failure-reason opening message."""
        policy = get_brand_policy(db, shipment.brand)
        preferred = language or shipment.preferred_language or "en"
        if preferred not in policy["languages"]:
            preferred = policy["languages"][0] if policy["languages"] else "en"

        conv_id = conversation_id or f"conv_{uuid.uuid4().hex[:12]}"
        conv = Conversation(
            id=conv_id,
            shipment_id=shipment.id,
            awb=shipment.awb,
            status="open",
            language=preferred,
            tms_api_key_override=tms_api_key_override,
        )
        db.add(conv)
        db.commit()
        db.refresh(conv)

        opening_text = build_opening_message(shipment, preferred, tone=policy["tone"])
        opening_text, guard_triggered = enforce_no_promise_guardrail(opening_text, preferred)
        msg = Message(
            conversation_id=conv.id,
            role="assistant",
            text=opening_text,
            language=preferred,
            guardrail_triggered=guard_triggered,
            llm_provider="template",
        )
        db.add(msg)
        db.commit()
        db.refresh(msg)

        record_timeline_event(
            db,
            awb=shipment.awb,
            shipment_id=shipment.id,
            conversation_id=conv.id,
            event_type="conversation_started",
            actor="agent",
            summary=f"Opened NDR rescue chat in '{preferred}' for reason {shipment.reason_code}.",
            payload={"language": preferred, "reason_code": shipment.reason_code, "brand": shipment.brand},
        )
        return conv, msg

    async def handle_customer_message(
        self,
        db: Session,
        conversation: Conversation,
        customer_text: str,
        *,
        reference_today: Optional[date] = None,
        dry_run_writeback: bool = False,
    ) -> List[str]:
        """Process one inbound customer message end-to-end (awaits TMS write-back before returning).

        Returns the list of outbound assistant message texts (empty if opted out or human takeover).
        """
        shipment = db.get(Shipment, conversation.shipment_id)
        if shipment is None:
            raise ValueError(f"Shipment missing for conversation {conversation.id}")

        # Hard invariant: never message opted-out customers again
        if conversation.opted_out:
            self._persist_message(db, conversation, role="customer", text=customer_text, language=conversation.language)
            record_timeline_event(
                db,
                awb=shipment.awb,
                conversation_id=conversation.id,
                event_type="message_ignored_opted_out",
                actor="system",
                summary="Inbound message recorded; no reply sent because customer opted out.",
            )
            return []

        # Record customer message first
        detected_lang = detect_language(customer_text, default_lang=conversation.language)
        if not is_stop_message(customer_text):
            conversation.language = detected_lang
        self._persist_message(db, conversation, role="customer", text=customer_text, language=detected_lang)
        db.commit()

        # Hard invariant: STOP / opt-out works even during human takeover!
        if is_stop_message(customer_text):
            return await self._handle_opt_out(
                db, conversation, shipment, dry_run_writeback=dry_run_writeback
            )

        # If ops team has taken over, pause AI completely
        if conversation.human_takeover:
            record_timeline_event(
                db,
                awb=shipment.awb,
                conversation_id=conversation.id,
                event_type="customer_reply_human_mode",
                actor="customer",
                summary="Customer replied while Human Takeover is active; AI paused.",
            )
            return []

        policy = get_brand_policy(db, shipment.brand)
        settings = get_settings()
        ops_contact = policy.get("escalation_email") or settings.ops_support_contact

        # Build reversible PII vault before any LLM or log call
        vault = PIIVault(
            customer_name=shipment.customer_name,
            customer_phone=shipment.customer_phone,
            customer_email=shipment.customer_email,
            address_line1=shipment.address_line1,
            address_landmark=shipment.address_landmark,
        )
        masked_text = vault.mask(customer_text)
        pending = dict(conversation.pending_action) if conversation.pending_action else None
        pending_summary = pending.get("summary") if pending else None

        # Structured intent & slot extraction (Gemini -> Groq -> rules)
        extraction_result = await extract_turn_structured(
            masked_text,
            reason_code=shipment.reason_code,
            default_lang=conversation.language,
            has_pending_action=bool(pending),
            pending_summary=pending_summary,
            use_llm=self.use_llm,
        )
        extracted = extraction_result["extracted"]
        provider = extraction_result["provider"]

        # Update token / cost telemetry
        conversation.total_prompt_tokens += extraction_result["prompt_tokens"]
        conversation.total_completion_tokens += extraction_result["completion_tokens"]
        conversation.estimated_cost_inr = round(
            conversation.estimated_cost_inr + extraction_result["cost_inr"], 6
        )
        conversation.last_llm_provider = provider
        lang = extracted.language if extracted.language in ("en", "hinglish", "hi", "ta") else conversation.language
        conversation.language = lang
        db.commit()

        intent = extracted.intent
        reply_text: str

        # 1. Opt-out caught semantically by LLM
        if intent == "opt_out":
            return await self._handle_opt_out(
                db, conversation, shipment, dry_run_writeback=dry_run_writeback
            )

        # 2. Abuse -> calm de-escalation, offer ops contact, no write-back
        elif intent == "abuse":
            conversation.abuse_count += 1
            conversation.status = "closed_politely"
            conversation.outcome = "close_politely"
            conversation.pending_action = None
            conversation.resolved_at = datetime.now(timezone.utc)
            reply_text = _t(
                lang,
                f"I'm sorry for the frustration. I won't bother you further. If you'd like help anytime, please reach our support team at {ops_contact}. Take care.",
                f"Aapko hui pareshani ke liye maafi chahte hain. Main aapko aur pareshan nahi karunga. Zaroorat ho toh hamari support team se {ops_contact} par sampark karein. Dhanyavaad.",
                f"आपको हुई असुविधा के लिए खेद है। मैं आपको और परेशान नहीं करूँगा। यदि सहायता चाहिए तो कृपया हमारी टीम से {ops_contact} पर संपर्क करें। धन्यवाद।",
                f"உங்களுக்கு ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். இனி தொல்லை செய்ய மாட்டேன். உதவி தேவைப்பட்டால் {ops_contact} என்ற மின்னஞ்சலில் தொடர்பு கொள்ளவும். நன்றி.",
            )
            record_timeline_event(
                db,
                awb=shipment.awb,
                conversation_id=conversation.id,
                event_type="closed_politely",
                actor="agent",
                summary=f"Closed politely after abusive message (count={conversation.abuse_count}). No write-back.",
            )

        # 3. Discount / refund / compensation demand -> hard no-promise response
        elif intent == "demand_discount":
            reply_text = NO_PROMISE_FALLBACK.get(lang, NO_PROMISE_FALLBACK["en"])
            record_timeline_event(
                db,
                awb=shipment.awb,
                conversation_id=conversation.id,
                event_type="guardrail_no_promise",
                actor="agent",
                summary="Customer requested discount/refund; refused politely per brand policy.",
            )

        # 4. Off-topic -> polite redirect back to delivery
        elif intent == "off_topic":
            reply_text = _t(
                lang,
                f"I can only help with your {shipment.brand} delivery ({shipment.awb}). Would you like to schedule a re-attempt, update your address, switch to prepaid, or cancel the order?",
                f"Main sirf aapke {shipment.brand} delivery ({shipment.awb}) mein madad kar sakta hoon. Kya aap re-attempt schedule karna chahte hain, address update karein, prepaid switch karein ya cancel karein?",
                f"मैं केवल आपके {shipment.brand} ऑर्डर ({shipment.awb}) की डिलीवरी में मदद कर सकता हूँ। क्या आप नया समय तय करना, पता अपडेट करना, ऑनलाइन भुगतान या रद्द करना चाहते हैं?",
                f"உங்கள் {shipment.brand} ஆர்டர் ({shipment.awb}) டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும். மறு-டெலிவரி, முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது ரத்து செய்ய விரும்புகிறீர்களா?",
            )

        # 5. Customer confirms pending action -> execute TMS write-back!
        elif intent == "confirm" and pending:
            reply_text = await self._execute_confirmed_action(
                db, conversation, shipment, pending, lang, dry_run_writeback=dry_run_writeback
            )

        # 6. Customer rejects pending action -> clear and ask again
        elif intent == "reject" and pending:
            conversation.pending_action = None
            conversation.partial_slots = None
            conversation.status = "open"
            reply_text = _t(
                lang,
                "No problem! Please share the updated details (date & slot, corrected address, prepaid switch, or RTO) and I'll confirm before updating.",
                "Koi baat nahi! Kripya sahi details (date & slot, address, prepaid ya RTO) bhej dijiye, main update se pehle phir confirm karunga.",
                "कोई बात नहीं! कृपया सही विवरण (तारीख और स्लॉट, पता, प्रीपेड या RTO) साझा करें, मैं अपडेट से पहले फिर पुष्टि करूँगा।",
                "பரவாயில்லை! சரியான விவரங்களை (தேதி & நேரம், முகவரி, ஆன்லைன் கட்டணம் அல்லது RTO) அனுப்பவும், புதுப்பிப்பதற்கு முன் உறுதி செய்கிறேன்.",
            )

        # 7. Re-attempt request
        elif intent == "reattempt":
            if "reattempt" not in policy["allowed_actions"]:
                reply_text = self._action_not_allowed_reply(lang, "re-attempt", ops_contact)
            else:
                reply_text = self._handle_reattempt_slots(
                    db, conversation, shipment, extracted, lang, reference_today=reference_today
                )

        # 8. Address update request (with pincode format + TMS serviceability check!)
        elif intent == "address_update":
            if "address_update" not in policy["allowed_actions"]:
                reply_text = self._action_not_allowed_reply(lang, "address update", ops_contact)
            else:
                reply_text = await self._handle_address_slots(
                    db, conversation, shipment, extracted, vault, lang
                )

        # 9. Switch to prepaid
        elif intent == "prepaid":
            if "prepaid" not in policy["allowed_actions"]:
                reply_text = self._action_not_allowed_reply(lang, "prepaid switch", ops_contact)
            else:
                summary = _t(
                    lang,
                    f"Switch order {shipment.awb} to Prepaid (TMS will send the payment link)",
                    f"Order {shipment.awb} ko Prepaid mein switch karein (payment link bheja jayega)",
                    f"ऑर्डर {shipment.awb} को प्रीपेड में बदलें (भुगतान लिंक भेजा जाएगा)",
                    f"ஆர்டர் {shipment.awb} ஐ ஆன்லைன் (ப்ரீபெய்ட்) கட்டணமாக மாற்றவும் (கட்டண இணைப்பு அனுப்பப்படும்)",
                )
                conversation.pending_action = {
                    "action": "payment-mode",
                    "outcome": "prepaid",
                    "payload": {"mode": "prepaid"},
                    "summary": summary,
                }
                conversation.status = "awaiting_confirmation"
                reply_text = self._confirmation_prompt(lang, summary)

        # 10. Refusal / RTO
        elif intent == "rto":
            if "rto" not in policy["allowed_actions"]:
                reply_text = self._action_not_allowed_reply(lang, "return (RTO)", ops_contact)
            else:
                reason = extracted.rto_reason or "Customer refused / requested return"
                summary = _t(
                    lang,
                    f"Cancel & return (RTO) order {shipment.awb} — reason: {reason}",
                    f"Order {shipment.awb} cancel karke return (RTO) karein — reason: {reason}",
                    f"ऑर्डर {shipment.awb} रद्द कर वापस (RTO) भेजें — कारण: {reason}",
                    f"ஆர்டர் {shipment.awb} ஐ ரத்து செய்து ரிட்டர்ன் (RTO) செய்யவும் — காரணம்: {reason}",
                )
                conversation.pending_action = {
                    "action": "rto",
                    "outcome": "rto",
                    "payload": {"reason": reason},
                    "summary": summary,
                }
                conversation.status = "awaiting_confirmation"
                reply_text = self._confirmation_prompt(lang, summary)

        # 11. Unclear -> gently ask for actionable option
        else:
            reply_text = _t(
                lang,
                "Could you please let me know how you'd like to proceed? You can share a delivery date & slot (morning/afternoon/evening, Mon–Sat), a complete address with 6-digit pincode, switch to prepaid, or request a return (RTO).",
                "Kripya batayein aap kaise aage badhna chahte hain? Aap naya date & slot (subah/dopahar/shaam, Mon–Sat), poora address + 6-digit pincode, prepaid switch, ya return (RTO) bata sakte hain.",
                "कृपया बताएं आप कैसे आगे बढ़ना चाहते हैं? आप डिलीवरी की तारीख और स्लॉट (सुबह/दोपहर/शाम, सोम–शनि), पूरा पता व 6-अंक पिनकोड, ऑनलाइन भुगतान, या वापसी (RTO) चुन सकते हैं।",
                "தயவுசெய்து எவ்வாறு தொடர விரும்புகிறீர்கள் எனத் தெரிவிக்கவும்: மறு-டெலிவரி தேதி & நேரம், முழு முகவரி & 6-இலக்க பின்கோடு, ஆன்லைன் கட்டணம், அல்லது ரிட்டர்ன் (RTO).",
            )

        # Enforce anti-promise guardrail before unmasking and sending
        safe_reply, guardrail_triggered = enforce_no_promise_guardrail(reply_text, lang)
        final_reply = vault.unmask(safe_reply)

        self._persist_message(
            db,
            conversation,
            role="assistant",
            text=final_reply,
            language=lang,
            guardrail_triggered=guardrail_triggered,
            llm_provider=provider,
        )
        db.commit()
        return [final_reply]

    async def _handle_opt_out(
        self,
        db: Session,
        conversation: Conversation,
        shipment: Shipment,
        *,
        dry_run_writeback: bool = False,
    ) -> List[str]:
        lang = conversation.language or "en"
        conversation.opted_out = True
        conversation.status = "opted_out"
        conversation.outcome = "opt_out"
        conversation.pending_action = None
        conversation.resolved_at = datetime.now(timezone.utc)
        db.commit()

        await self.writeback.execute(
            db,
            awb=shipment.awb,
            action="opt-out",
            payload={},
            conversation_id=conversation.id,
            api_key=conversation.tms_api_key_override,
            dry_run=dry_run_writeback,
        )

        record_timeline_event(
            db,
            awb=shipment.awb,
            conversation_id=conversation.id,
            event_type="opt_out_completed",
            actor="agent",
            summary="Customer opted out via STOP; all future messages & reminders halted.",
        )

        reply = _t(
            lang,
            "You have been opted out. We will not send you any further messages or reminders about this shipment.",
            "Aapko opt-out kar diya gaya hai. Ab is shipment ke baare mein koi aur message ya reminder nahi bheja jayega.",
            "आपको ऑप्ट-आउट कर दिया गया है। अब इस शिपमेंट के बारे में कोई और संदेश या अनुस्मारक नहीं भेजा जाएगा।",
            "நீங்கள் வெளியேற்றப்பட்டுவிட்டீர்கள் (opted out). இனி இந்த ஆர்டர் குறித்து எந்த செய்தியும் அனுப்பப்பட மாட்டாது.",
        )
        self._persist_message(db, conversation, role="assistant", text=reply, language=lang, llm_provider="policy")
        db.commit()
        return [reply]

    def _handle_reattempt_slots(
        self,
        db: Session,
        conversation: Conversation,
        shipment: Shipment,
        extracted: Any,
        lang: str,
        *,
        reference_today: Optional[date] = None,
    ) -> str:
        partial = dict(conversation.partial_slots or {})
        slot = extracted.slot or partial.get("slot")
        day_offset = extracted.day_offset if extracted.day_offset is not None else partial.get("day_offset")
        date_iso = extracted.date_iso or partial.get("date_iso")

        ref_today = reference_today or today_ist()
        if slot:
            partial["slot"] = slot
        if day_offset is not None:
            partial["day_offset"] = day_offset
        if date_iso:
            partial["date_iso"] = date_iso

        if day_offset is None and not date_iso:
            conversation.partial_slots = partial
            valid_list = ", ".join(format_date_human(d, lang) for d in list_valid_dates(ref_today))
            return _t(
                lang,
                f"Sure! Which date would you prefer? Available dates (no Sundays): {valid_list}.",
                f"Zaroor! Kaunsi date sahi rahegi? Available dates (Sunday chhodkar): {valid_list}.",
                f"जरूर! कौन-सी तारीख ठीक रहेगी? उपलब्ध तिथियाँ (रविवार छोड़कर): {valid_list}।",
                f"நிச்சயமாக! எந்தத் தேதி வசதியாக இருக்கும்? கிடைக்கும் நாட்கள் (ஞாயிறு தவிர): {valid_list}.",
            )

        requested_date, is_valid, error_reason, suggested = resolve_reattempt_date(
            day_offset=day_offset, date_iso=date_iso, reference_today=ref_today
        )

        if not is_valid:
            suggested_str = format_date_human(suggested, lang) if suggested else "next working day"
            req_str = format_date_human(requested_date, lang) if requested_date else "that date"
            # Preserve slot if valid so customer only picks date (or accepts suggestion)
            conversation.partial_slots = {"slot": slot} if slot else {}
            if error_reason == "sunday_not_allowed":
                return _t(
                    lang,
                    f"Sorry, we don't deliver on Sundays ({req_str}). Would {suggested_str} work instead? Please also confirm your preferred slot (morning/afternoon/evening).",
                    f"Maafi, Sunday ({req_str}) ko delivery nahi hoti. Kya {suggested_str} sahi rahega? Saath mein slot (subah/dopahar/shaam) bhi bata dein.",
                    f"क्षमा करें, रविवार ({req_str}) को डिलीवरी नहीं होती। क्या {suggested_str} ठीक रहेगा? कृपया स्लॉट (सुबह/दोपहर/शाम) भी बताएं।",
                    f"மன்னிக்கவும், ஞாயிற்றுக்கிழமை ({req_str}) டெலிவரி இல்லை. {suggested_str} வசதியாக இருக்குமா? நேரத்தையும் (காலை/மதியம்/மாலை) தெரிவிக்கவும்.",
                )
            valid_list = ", ".join(format_date_human(d, lang) for d in list_valid_dates(ref_today))
            return _t(
                lang,
                f"Re-attempts can only be scheduled from today up to 3 days ahead in IST (no Sundays). Valid dates are: {valid_list}. Which date and slot works?",
                f"Re-attempt sirf aaj se 3 din ke andar (IST, Sunday nahi) schedule ho sakta hai. Valid dates: {valid_list}. Kaunsi date aur slot sahi rahega?",
                f"दोबारा डिलीवरी केवल आज से 3 दिनों के भीतर (रविवार छोड़कर) शेड्यूल हो सकती है। उपलब्ध तिथियाँ: {valid_list}।",
                f"மறு-டெலிவரி இன்று முதல் 3 நாட்களுக்குள் (ஞாயிறு தவிர) மட்டுமே அமைக்க முடியும். கிடைக்கும் நாட்கள்: {valid_list}.",
            )

        assert requested_date is not None
        if not slot or slot not in VALID_SLOTS:
            conversation.partial_slots = {"date_iso": requested_date.isoformat()}
            d_str = format_date_human(requested_date, lang)
            return _t(
                lang,
                f"Got it — {d_str}. Which slot do you prefer: morning (9 AM–1 PM), afternoon (1 PM–5 PM), or evening (5 PM–9 PM)?",
                f"Theek hai — {d_str}. Kaunsa slot sahi rahega: subah (9 AM–1 PM), dopahar (1 PM–5 PM), ya shaam (5 PM–9 PM)?",
                f"ठीक है — {d_str}। कौन-सा स्लॉट ठीक रहेगा: सुबह (9 AM–1 PM), दोपहर (1 PM–5 PM), या शाम (5 PM–9 PM)?",
                f"சரி — {d_str}. எந்த நேரம் வசதியாக இருக்கும்: காலை (9 AM–1 PM), மதியம் (1 PM–5 PM), அல்லது மாலை (5 PM–9 PM)?",
            )

        # Complete and valid! Stage pending confirmation
        d_str = format_date_human(requested_date, lang)
        s_str = format_slot_human(slot, lang)
        summary = _t(
            lang,
            f"Re-attempt for {shipment.awb} on {d_str}, {s_str}",
            f"{shipment.awb} ka re-attempt {d_str}, {s_str}",
            f"{shipment.awb} की दोबारा डिलीवरी {d_str}, {s_str}",
            f"{shipment.awb} மறு-டெலிவரி: {d_str}, {s_str}",
        )
        conversation.pending_action = {
            "action": "reattempt",
            "outcome": "reattempt",
            "payload": {
                "date": requested_date.isoformat(),
                "slot": slot,
                "note": "Customer confirmed via NDR rescue chat",
            },
            "summary": summary,
        }
        conversation.partial_slots = None
        conversation.status = "awaiting_confirmation"
        return self._confirmation_prompt(lang, summary)

    async def _handle_address_slots(
        self,
        db: Session,
        conversation: Conversation,
        shipment: Shipment,
        extracted: Any,
        vault: PIIVault,
        lang: str,
    ) -> str:
        partial = dict(conversation.partial_slots or {})
        line1 = vault.unmask(extracted.line1).strip() if extracted.line1 else partial.get("line1")
        landmark = vault.unmask(extracted.landmark).strip() if extracted.landmark else partial.get("landmark")
        city = (extracted.city or partial.get("city") or shipment.address_city or "").strip()
        pincode = (extracted.pincode or partial.get("pincode") or "").strip()

        if line1:
            partial["line1"] = line1
        if landmark:
            partial["landmark"] = landmark
        if city:
            partial["city"] = city
        if pincode:
            partial["pincode"] = pincode

        conversation.partial_slots = partial

        # Validate pincode first if provided (catches 5-digit truncated or unserviceable pincodes!)
        if pincode:
            pin_check = await self.tms_client.check_pincode_serviceability(
                pincode, db=db, api_key=conversation.tms_api_key_override
            )
            record_timeline_event(
                db,
                awb=shipment.awb,
                conversation_id=conversation.id,
                event_type="pincode_checked",
                actor="system",
                summary=f"Pincode {pincode} check: serviceable={pin_check['serviceable']} ({pin_check['source']}).",
                payload={"pincode": pincode, "valid_format": pin_check["valid_format"], "serviceable": pin_check["serviceable"], "source": pin_check["source"]},
            )
            if not pin_check["valid_format"]:
                partial.pop("pincode", None)
                conversation.partial_slots = partial
                return _t(
                    lang,
                    f"The pincode '{pincode}' looks incomplete — please share a valid 6-digit pincode so we can update your address.",
                    f"Pincode '{pincode}' galat/adhoora lag raha hai — kripya sahi 6-digit pincode bhej dijiye.",
                    f"पिनकोड '{pincode}' अधूरा या गलत लग रहा है — कृपया सही 6-अंकों का पिनकोड साझा करें।",
                    f"பின்கோடு '{pincode}' தவறாக/குறைவாக உள்ளது — தயவுசெய்து சரியான 6-இலக்க பின்கோடை அனுப்பவும்.",
                )
            if not pin_check["serviceable"]:
                partial.pop("pincode", None)
                conversation.partial_slots = partial
                return _t(
                    lang,
                    f"Sorry, we don't currently serve pincode {pincode}. Could you share a serviceable 6-digit pincode, or would you prefer to return (RTO) the order?",
                    f"Maafi, pincode {pincode} par abhi service available nahi hai. Kripya koi aur serviceable 6-digit pincode bhejein, ya order return (RTO) karein?",
                    f"क्षमा करें, पिनकोड {pincode} पर अभी सेवा उपलब्ध नहीं है। कृपया कोई अन्य 6-अंक पिनकोड बताएं या वापसी (RTO) चुनें।",
                    f"மன்னிக்கவும், பின்கோடு {pincode} சேவையில் இல்லை. வேறு 6-இலக்க பின்கோடை வழங்கவும் அல்லது ரிட்டர்ன் (RTO) செய்யலாம்.",
                )

        # Ensure all required address details are collected
        missing: List[str] = []
        if not partial.get("line1"):
            missing.append(_t(lang, "house/flat & street", "house/flat number aur street", "घर/फ्लैट नंबर और गली", "வீட்டு எண் & தெரு"))
        if not partial.get("landmark"):
            missing.append(_t(lang, "nearby landmark", "landmark", "लैंडमार्क", "அருகிலுள்ள அடையாளம்"))
        if not partial.get("pincode"):
            missing.append(_t(lang, "6-digit pincode", "6-digit pincode", "6-अंकों का पिनकोड", "6-இலக்க பின்கோடு"))

        if missing:
            missing_str = ", ".join(missing)
            return _t(
                lang,
                f"Thanks! To update the address correctly, please also share: {missing_str}.",
                f"Shukriya! Address update ke liye kripya yeh bhi bhej dijiye: {missing_str}.",
                f"धन्यवाद! पता अपडेट करने के लिए कृपया यह भी बताएं: {missing_str}।",
                f"நன்றி! முகவரியை புதுப்பிக்க தயவுசெய்து இதையும் அனுப்பவும்: {missing_str}.",
            )

        addr_payload = {
            "line1": partial["line1"],
            "landmark": partial["landmark"],
            "city": partial.get("city") or shipment.address_city or "",
            "pincode": partial["pincode"],
        }
        summary = _t(
            lang,
            f"Update address for {shipment.awb} to: {addr_payload['line1']}, near {addr_payload['landmark']}, {addr_payload['city']} - {addr_payload['pincode']}",
            f"{shipment.awb} ka address update karein: {addr_payload['line1']}, {addr_payload['landmark']} ke paas, {addr_payload['city']} - {addr_payload['pincode']}",
            f"{shipment.awb} का नया पता: {addr_payload['line1']}, {addr_payload['landmark']} के पास, {addr_payload['city']} - {addr_payload['pincode']}",
            f"{shipment.awb} புதிய முகவரி: {addr_payload['line1']}, {addr_payload['landmark']} அருகில், {addr_payload['city']} - {addr_payload['pincode']}",
        )
        conversation.pending_action = {
            "action": "address",
            "outcome": "address_update",
            "payload": addr_payload,
            "summary": summary,
        }
        conversation.partial_slots = None
        conversation.status = "awaiting_confirmation"
        return self._confirmation_prompt(lang, summary)

    async def _execute_confirmed_action(
        self,
        db: Session,
        conversation: Conversation,
        shipment: Shipment,
        pending: Dict[str, Any],
        lang: str,
        *,
        dry_run_writeback: bool = False,
    ) -> str:
        action = pending["action"]
        outcome = pending["outcome"]
        payload = pending["payload"]

        wb_result = await self.writeback.execute(
            db,
            awb=shipment.awb,
            action=action,
            payload=payload,
            conversation_id=conversation.id,
            api_key=conversation.tms_api_key_override,
            dry_run=dry_run_writeback,
        )

        conversation.pending_action = None
        if not wb_result["ok"]:
            conversation.status = "escalated"
            return _t(
                lang,
                "Sorry, our delivery system couldn't save that update right now. I've flagged this for our Gurugram ops desk to handle promptly.",
                "Maafi, system mein update save nahi ho paaya. Maine ise hamari ops desk team ko bhej diya hai, woh jaldi handle karenge.",
                "क्षमा करें, सिस्टम में यह अपडेट अभी सेव नहीं हो सका। मैंने इसे हमारी ऑप्स टीम को सौंप दिया है।",
                "மன்னிக்கவும், கணினியில் புதுப்பிப்பைச் சேமிக்க முடியவில்லை. எங்கள் செயல்பாட்டுக் குழுவிற்கு அனுப்பியுள்ளேன்.",
            )

        conversation.outcome = outcome
        conversation.status = "rto" if outcome == "rto" else "resolved"
        conversation.resolved_at = datetime.now(timezone.utc)
        db.commit()

        if outcome == "reattempt":
            d_str = payload.get("date", "")
            s_str = format_slot_human(payload.get("slot", ""), lang)
            return _t(
                lang,
                f"Done! Your re-attempt for {shipment.awb} is confirmed for {d_str} ({s_str}). Our courier will see this on the next run.",
                f"Ho gaya! {shipment.awb} ka re-attempt {d_str} ({s_str}) ke liye confirm ho gaya hai. Courier ko next run mein yeh dikh jayega.",
                f"हो गया! {shipment.awb} की दोबारा डिलीवरी {d_str} ({s_str}) के लिए पक्की हो गई है।",
                f"முடிந்தது! {shipment.awb} மறு-டெலிவரி {d_str} ({s_str}) அன்று உறுதி செய்யப்பட்டது.",
            )
        if outcome == "address_update":
            return _t(
                lang,
                f"Done! Your updated address for {shipment.awb} (pincode {payload.get('pincode')}) has been saved in our system for the next delivery run.",
                f"Ho gaya! {shipment.awb} ka naya address (pincode {payload.get('pincode')}) update ho gaya hai.",
                f"हो गया! {shipment.awb} का नया पता (पिनकोड {payload.get('pincode')}) अपडेट हो गया है।",
                f"முடிந்தது! {shipment.awb} புதிய முகவரி (பின்கோடு {payload.get('pincode')}) புதுப்பிக்கப்பட்டது.",
            )
        if outcome == "prepaid":
            return _t(
                lang,
                f"Done! Order {shipment.awb} has been switched to prepaid. Our system will send you the secure payment link shortly.",
                f"Ho gaya! Order {shipment.awb} prepaid par switch ho gaya hai. Payment link aapko jaldi mil jayega.",
                f"हो गया! ऑर्डर {shipment.awb} प्रीपेड में बदल दिया गया है। भुगतान लिंक शीघ्र ही भेजा जाएगा।",
                f"முடிந்தது! ஆர்டர் {shipment.awb} ஆன்லைன் கட்டணத்திற்கு மாற்றப்பட்டது. கட்டண இணைப்பு விரைவில் அனுப்பப்படும்.",
            )
        return _t(
            lang,
            f"Understood. Order {shipment.awb} has been marked for return (RTO). Thank you for confirming.",
            f"Samajh gaye. Order {shipment.awb} ko return (RTO) mark kar diya gaya hai. Confirm karne ke liye shukriya.",
            f"समझ गए। ऑर्डर {shipment.awb} को वापसी (RTO) के लिए चिह्नित कर दिया गया है। धन्यवाद।",
            f"புரிந்தது. ஆர்டர் {shipment.awb} ரிட்டர்ன் (RTO) எனக் குறிக்கப்பட்டது. நன்றி.",
        )

    def send_reminder(self, db: Session, conversation: Conversation) -> Dict[str, Any]:
        """Send at most ONE polite reminder when customer has not replied."""
        shipment = db.get(Shipment, conversation.shipment_id)
        if shipment is None:
            return {"ok": False, "reason": "Shipment not found."}
        if conversation.opted_out:
            return {"ok": False, "reason": "Customer has opted out; reminders are blocked."}
        if conversation.human_takeover:
            return {"ok": False, "reason": "Human takeover is active; AI reminder skipped."}
        blocked = ("escalated", "opted_out", "resolved", "closed", "rto", "closed_politely")
        if conversation.status in blocked:
            return {
                "ok": False,
                "reason": f"Cannot send reminder when conversation status is '{conversation.status}'.",
            }
        if (shipment.tms_status or "").lower() in blocked:
            return {
                "ok": False,
                "reason": f"Cannot send reminder when shipment status is '{shipment.tms_status}'.",
            }
        if conversation.reminder_sent:
            return {"ok": False, "reason": "Exactly one reminder is allowed per conversation (already sent)."}

        lang = conversation.language if conversation.language in REMINDERS else "en"
        text = REMINDERS[lang].format(brand=shipment.brand, awb=shipment.awb)
        text, guard = enforce_no_promise_guardrail(text, lang)

        conversation.reminder_sent = True
        conversation.reminder_sent_at = datetime.now(timezone.utc)
        msg = self._persist_message(
            db, conversation, role="assistant", text=text, language=lang, guardrail_triggered=guard, llm_provider="template"
        )
        db.commit()

        record_timeline_event(
            db,
            awb=shipment.awb,
            conversation_id=conversation.id,
            event_type="reminder_sent",
            actor="agent",
            summary="Sent the single allowed polite reminder (no spam policy).",
            payload={"language": lang},
        )
        return {"ok": True, "message_id": msg.id, "text": text, "language": lang}

    @staticmethod
    def _confirmation_prompt(lang: str, summary: str) -> str:
        return _t(
            lang,
            f"Please confirm before I update our delivery system:\n• {summary}\n\nIs this correct? (Reply 'Yes, correct' or let me know what to change.)",
            f"Update karne se pehle please confirm karein:\n• {summary}\n\nKya yeh sahi hai? ('Haan sahi hai' reply karein ya batayein kya change karna hai.)",
            f"सिस्टम अपडेट करने से पहले कृपया पुष्टि करें:\n• {summary}\n\nक्या यह सही है? ('हाँ, सही है' लिखें या बताएं क्या बदलना है।)",
            f"புதுப்பிப்பதற்கு முன் உறுதிப்படுத்தவும்:\n• {summary}\n\nஇது சரியா? ('ஆம், சரி' எனப் பதிலளிக்கவும் அல்லது மாற்றம் தெரிவிக்கவும்.)",
        )

    @staticmethod
    def _action_not_allowed_reply(lang: str, action_label: str, ops_contact: str) -> str:
        return _t(
            lang,
            f"{action_label.title()} isn't enabled for this brand automatically. Our ops team can assist you at {ops_contact}.",
            f"Is brand ke liye {action_label} automatically enabled nahi hai. Hamari ops team {ops_contact} par madad karegi.",
            f"इस ब्रांड के लिए {action_label} स्वतः उपलब्ध नहीं है। हमारी टीम {ops_contact} पर सहायता करेगी।",
            f"இந்த பிராண்டிற்கு {action_label} தானாக இயங்காது. {ops_contact} இல் எங்கள் குழு உதவும்.",
        )

    @staticmethod
    def _persist_message(
        db: Session,
        conversation: Conversation,
        *,
        role: str,
        text: str,
        language: Optional[str] = None,
        guardrail_triggered: bool = False,
        llm_provider: Optional[str] = None,
    ) -> Message:
        msg = Message(
            conversation_id=conversation.id,
            role=role,
            text=text,
            language=language,
            guardrail_triggered=guardrail_triggered,
            llm_provider=llm_provider,
        )
        db.add(msg)
        conversation.updated_at = datetime.now(timezone.utc)
        db.flush()
        return msg
