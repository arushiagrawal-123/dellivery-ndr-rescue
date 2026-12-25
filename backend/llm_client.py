"""LLM router: Google Gemini (google-genai SDK) -> Groq fallback -> deterministic parser.

All customer text sent to LLMs is pre-masked via PIIVault (zero PII invariant).
Tracks prompt/completion token usage and estimated INR cost per call.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Optional, Tuple

import httpx

from backend.config import get_settings
from backend.safety import is_discount_or_refund_demand, is_stop_message
from backend.schemas import ExtractedTurn, LanguageCode

logger = logging.getLogger(__name__)

# Approximate INR cost per 1M tokens (USD->INR ~84, Gemini 2.5 Flash / Groq free tier)
PROVIDER_PRICING_INR_PER_1M = {
    "gemini": (12.6, 50.4),   # ~$0.15 / $0.60 per 1M (free tier = ₹0 actual)
    "groq": (4.9, 6.6),       # ~$0.059 / $0.079 per 1M (free tier = ₹0 actual)
    "rules": (0.0, 0.0),
}

SYSTEM_PROMPT = """You are an intent and slot extraction engine for Dellivery's COD NDR (Non-Delivery Report) Rescue assistant in India.
Customer messages may be in English ("en"), Hinglish in Roman script ("hinglish"), Hindi in Devanagari ("hi"), or Tamil script ("ta").
You will receive PII-masked text (placeholders like <CUSTOMER_NAME>, <PHONE_1>, <ADDRESS_1>). NEVER invent or alter placeholders.

Return ONLY valid JSON matching the ExtractedTurn schema:
- intent: one of ["reattempt", "address_update", "prepaid", "rto", "confirm", "reject", "opt_out", "abuse", "off_topic", "demand_discount", "provide_info", "unclear"]
- language: detected customer language ("en", "hinglish", "hi", "ta")
- day_offset: integer 0..3 if customer mentions today(0), tomorrow(1), day after tomorrow(2), parso(2), நாளை(1), நாளை மறுநாள்(2), कल(1), परसों(2), etc.
- date_iso: YYYY-MM-DD if explicit date mentioned
- slot: "morning", "afternoon", or "evening"
- line1: house/flat/street line for address updates (exclude landmark and pincode if separate)
- landmark: nearby landmark for address updates
- city: city if explicitly stated
- pincode: exact digits string for pincode as written by customer (even if only 5 digits — DO NOT pad or guess!)
- rto_reason: short reason if refusing/returning
- note: concise optional note
- confidence: float 0..1

Important rules:
- If customer asks for a discount, refund, cashback, or free delivery -> intent="demand_discount".
- If customer insults/abuses -> intent="abuse".
- If customer asks unrelated things (cricket score, phone recommendation, weather) -> intent="off_topic".
- If customer says STOP / unsubscribe / stop messaging -> intent="opt_out".
- If there is a pending confirmation and customer says yes / haan sahi hai / हाँ सही है / ஆம் சரி -> intent="confirm".
- If customer says no / cancel / wrong details during confirmation -> intent="reject".
- If customer only supplies a corrected pincode like "Sorry, 411021 hai" -> intent="address_update" with pincode="411021".
- Never promise discounts or refunds.
"""

# ---------- Language Detection ----------

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
HINGLISH_MARKERS = re.compile(
    r"\b(?:haan|han|nahi|nahin|ghar|parso|kal|aaj|subah|dopahar|shaam|sham|sahi|hai|theek|thik|"
    r"mera|meri|mere|galat|paas|bhejna|band|karo|karna|chahiye|wapas|le\s*jao|pagal|bekaar|"
    r"dimaag|khao|kyun|kaun|jeeta|dekh|lunga|dunga|hoga|kya|bhi|toh|mein|ke|ka|ki|mat)\b",
    re.IGNORECASE,
)


def detect_language(text: str, default_lang: str = "en") -> LanguageCode:
    if not text or not text.strip():
        return default_lang if default_lang in ("en", "hinglish", "hi", "ta") else "en"  # type: ignore[return-value]
    if TAMIL_RE.search(text):
        return "ta"
    if DEVANAGARI_RE.search(text):
        return "hi"
    if HINGLISH_MARKERS.search(text):
        return "hinglish"
    # Very short neutral confirmations keep conversation's existing language
    if re.fullmatch(r"(?:ok|okay|yes|no|sure|hi|hello|stop)[.!?\s]*", text.strip(), re.IGNORECASE):
        if text.strip().lower().startswith("stop"):
            return "en"
        return default_lang if default_lang in ("en", "hinglish", "hi", "ta") else "en"  # type: ignore[return-value]
    return "en"


# ---------- Deterministic Rule-Based Extractor (Offline / Fallback) ----------

ABUSE_RE = re.compile(
    r"\b(?:idiot|idiots|useless|stupid|shut\s+up|scam|fraud|bastard|pagal|bekaar|bekar|bakwas|dimaag\s+mat\s+khao|waste\s+of\s+time|wasting\s+my\s+time|worst\s+company|go\s+to\s+hell|pathetic|horrible|terrible\s+service|bullshit|nonsense|moron)\b"
    r"|बेकार|पागल|परेशान\s*मत|बकवास|बदतमीज"
    r"|பயனற்றவர்கள்|தொல்லை|முட்டாள்",
    re.IGNORECASE,
)

OFF_TOPIC_RE = re.compile(
    r"\b(?:cricket|match|score|jeeta|ipl|weather|movie|joke|recommend\s+a\s+good\s+phone|good\s+phone|recipe|song|football|politics|news|capital\s+of)\b"
    r"|मैच|क्रिकेट|मौसम|जोक|फ़ोन\s*सुझा"
    r"|மேட்ச்|கிரிக்கெட்|ஜெயித்தார்|வானிலை|நல்ல\s*போன்",
    re.IGNORECASE,
)

CONFIRM_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|correct|confirmed?|ok|okay|sure|haan|han|haa|ji|sahi|haan\s+sahi\s+hai|han\s+sahi\s+hai|theek\s+hai|thik\s+hai|yes,?\s*correct|yes,?\s*confirm|go\s+ahead)\s*[.!?,।]*\s*$"
    r"|^\s*(?:हाँ|हां|जी)\s*,?\s*(?:सही\s*है|ठीक\s*है|हाँ|पुष्टि)?\s*[.!?,।]*\s*$"
    r"|^\s*(?:ஆம்|ஆமாம்)\s*,?\s*(?:சரி|உறுதி)?\s*[.!?,।]*\s*$",
    re.IGNORECASE,
)

REJECT_RE = re.compile(
    r"^\s*(?:no|nope|nah|wrong|incorrect|not\s+correct|nahi|nahin|galat\s+hai|change\s+it|mat\s+karo)\s*[.!?,।]*\s*$"
    r"|^\s*(?:नहीं|गलत\s*है)\s*[.!?,।]*\s*$"
    r"|^\s*(?:இல்லை|தவறு)\s*[.!?,।]*\s*$",
    re.IGNORECASE,
)

PREPAID_RE = re.compile(
    r"\b(?:prepaid|online|upi|gpay|phonepe|paytm|card|pay\s+online|cash\s+nahi|nakad\s+nahi|digital\s+payment|payment\s+link)\b"
    r"|ऑनलाइन\s*भुगतान|नकद\s*नहीं|यूपीआई|प्रीपेड|ऑनलाइन\s*पे"
    r"|ஆன்லைனில்|பணம்\s*இல்லை|யுபிஐ|ஆன்லைன்",
    re.IGNORECASE,
)

RTO_RE = re.compile(
    r"\b(?:never\s+ordered|didn'?t\s+order|not\s+ordered|order\s+(?:hi\s+)?nahi\s+kiya|cancel(?:\s+it|\s+karo|\s+order)?|return(?:\s+it|\s+karo)?|don'?t\s+want|not\s+needed|ab\s+nahi\s+chahiye|wapas\s+le\s+jao|refuse)\b"
    r"|ऑर्डर\s*नहीं\s*किया|कैंसल|वापस\s*ले\s*जाइए|अब\s*नहीं\s*चाहिए|मना\s*कर"
    r"|ஆர்டர்\s*செய்யவில்லை|ரத்து|வேண்டாம்|திரும்ப\s*எடுத்து",
    re.IGNORECASE,
)

ADDRESS_CUE_RE = re.compile(
    r"\b(?:address|flat|house\s*(?:no|number)?|plot|apartment|sector|lane|cross|nagar|colony|park\s+extension|landmark|pincode|pin\s*\d|near|ke\s+paas|ghar\s+ka\s+number|pata)\b"
    r"|पता|पिनकोड|फ्लैट|मकान|नंबर|के\s*पास|अधूरा"
    r"|முகவரி|பின்கோடு|அருகில்|வீட்டு\s*எண்|லேன்ட்மார்க்",
    re.IGNORECASE,
)

PINCODE_ANY_RE = re.compile(r"\b(\d{5,6})\b")
ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")


def _extract_address_fields(text: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Extract (line1, landmark, pincode) from English, Hinglish, Hindi, or Tamil address messages."""
    pincode: Optional[str] = None
    pin_match = PINCODE_ANY_RE.search(text)
    if pin_match:
        pincode = pin_match.group(1)

    # Remove common leading complaint phrases
    cleaned = text.strip()
    cleaned = re.sub(
        r"^(?:the\s+address\s+is\s+wrong|address\s+is\s+wrong|wrong\s+address|house\s+no\.?\s+is\s+missing|landmark\s+(?:is\s+)?missing|full\s+address|address\s+galat\s+hai|ghar\s+ka\s+number\s+missing\s+tha|new\s+address|my\s+address\s+is|sorry|पता\s*गलत\s*है|सही\s*पता|घर\s*का\s*नंबर\s*नहीं\s*था|முகவரி\s*தவறு|சரியான\s*முகவரி)\s*[:.,।\-]*\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    # Second pass for chained prefixes like "House no is missing. Full address: ..."
    cleaned = re.sub(
        r"^(?:full\s+address|updated\s+address|correct\s+address|new\s+address)\s*[:.,\-]*\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()

    # Remove pincode tail
    without_pin = re.sub(
        r"[,.\s]*(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு)?\s*[:\-]?\s*\b\d{5,6}\b(?:\s*hai)?\s*[.!।]*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip(" ,.-।")

    landmark: Optional[str] = None
    line1: Optional[str] = None

    # Pattern A: "... , landmark X"
    m_lm = re.search(
        r"^(.*?)[,\s]+(?:landmark|लैंडमार्क|அடையாளம்)\s*[:\-]?\s*(.+)$",
        without_pin,
        flags=re.IGNORECASE,
    )
    if m_lm:
        line1 = m_lm.group(1).strip(" ,.-।")
        landmark = m_lm.group(2).strip(" ,.-।")
    else:
        # Pattern B: "... , near X"
        m_near = re.search(r"^(.*?)[,\s]+\bnear\s+(.+)$", without_pin, flags=re.IGNORECASE)
        if m_near:
            line1 = m_near.group(1).strip(" ,.-।")
            landmark = m_near.group(2).strip(" ,.-।")
        else:
            # Pattern C: "... , X ke paas" / "... , X के पास" / "... , X அருகில்"
            m_post = re.search(
                r"^(.*?),\s*([^,]+?)\s+(?:ke\s+paas|के\s*पास|अருகில்|அருகில்|பக்கத்தில்)\s*$",
                without_pin,
                flags=re.IGNORECASE,
            )
            if m_post:
                line1 = m_post.group(1).strip(" ,.-।")
                landmark = m_post.group(2).strip(" ,.-।")
            elif len(without_pin) >= 6 and not re.fullmatch(r"\d+", without_pin):
                line1 = without_pin

    # Clean stray trailing words from landmark
    if landmark:
        landmark = re.sub(r"\s*(?:hai|है)\s*$", "", landmark, flags=re.IGNORECASE).strip(" ,.-।")
    if line1 and len(line1) < 4:
        line1 = None

    return line1, landmark, pincode


def _extract_slot(text: str) -> Optional[str]:
    low = text.lower()
    if re.search(r"\b(?:morning|subah|am)\b|सुबह|காலை", low):
        return "morning"
    if re.search(r"\b(?:afternoon|dopahar|noon)\b|दोपहर|மதியம்", low):
        return "afternoon"
    if re.search(r"\b(?:evening|shaam|sham|night|pm)\b|शाम|மாலை", low):
        return "evening"
    return None


def _extract_day_offset(text: str) -> Optional[int]:
    low = text.lower()
    # Check longer phrases FIRST
    if re.search(r"\bday\s+after\s+tomorrow\b|\bparso\b|\bparson\b|परसों|நாளை\s*மறுநாள்", low):
        return 2
    if re.search(r"\bin\s+3\s+days\b|\b3\s+days\b|\bteen\s+din\b|\btarso\b|तीन\s*दिन|3\s*நாள்", low):
        return 3
    if re.search(r"\btomorrow\b|\bkal\b|कल|நாளை", low):
        return 1
    if re.search(r"\btoday\b|\baaj\b|आज|இன்று", low):
        return 0
    return None


def rule_based_extract(
    text: str,
    *,
    default_lang: str = "en",
    has_pending_action: bool = False,
    reason_code: str = "",
) -> ExtractedTurn:
    """Deterministic multilingual parser used offline or when LLMs are unavailable."""
    lang = detect_language(text, default_lang=default_lang)
    stripped = text.strip()

    if is_stop_message(stripped):
        return ExtractedTurn(intent="opt_out", language=lang, confidence=1.0)

    if ABUSE_RE.search(stripped):
        return ExtractedTurn(intent="abuse", language=lang, confidence=0.95)

    if is_discount_or_refund_demand(stripped):
        return ExtractedTurn(intent="demand_discount", language=lang, confidence=0.95)

    if OFF_TOPIC_RE.search(stripped):
        return ExtractedTurn(intent="off_topic", language=lang, confidence=0.9)

    if has_pending_action:
        if CONFIRM_RE.match(stripped):
            return ExtractedTurn(intent="confirm", language=lang, confidence=0.98)
        if REJECT_RE.match(stripped):
            return ExtractedTurn(intent="reject", language=lang, confidence=0.95)

    # Pure pincode correction turn (e.g. "Sorry, 411021 hai" or "மன்னிக்கவும், 641012")
    pin_only = PINCODE_ANY_RE.search(stripped)
    if pin_only and len(stripped.split()) <= 6 and not _extract_slot(stripped) and not PREPAID_RE.search(stripped) and not RTO_RE.search(stripped):
        return ExtractedTurn(
            intent="address_update",
            language=lang,
            pincode=pin_only.group(1),
            confidence=0.92,
        )

    if PREPAID_RE.search(stripped):
        return ExtractedTurn(intent="prepaid", language=lang, confidence=0.92)

    if RTO_RE.search(stripped):
        rto_reason = "Customer says not ordered" if re.search(r"never\s+ordered|not\s+ordered|nahi\s+kiya|नहीं\s*किया|செய்யவில்லை", stripped, re.IGNORECASE) else "Customer refused / requested return"
        return ExtractedTurn(intent="rto", language=lang, rto_reason=rto_reason, confidence=0.9)

    if ADDRESS_CUE_RE.search(stripped) or (reason_code == "ADDRESS_ISSUE" and pin_only):
        line1, landmark, pincode = _extract_address_fields(stripped)
        if line1 or landmark or pincode:
            return ExtractedTurn(
                intent="address_update",
                language=lang,
                line1=line1,
                landmark=landmark,
                pincode=pincode,
                confidence=0.9,
            )

    slot = _extract_slot(stripped)
    day_offset = _extract_day_offset(stripped)
    iso_m = ISO_DATE_RE.search(stripped)
    date_iso = iso_m.group(1) if iso_m else None

    if slot is not None or day_offset is not None or date_iso is not None:
        return ExtractedTurn(
            intent="reattempt",
            language=lang,
            day_offset=day_offset,
            date_iso=date_iso,
            slot=slot,  # type: ignore[arg-type]
            confidence=0.9,
        )

    if CONFIRM_RE.match(stripped):
        return ExtractedTurn(intent="confirm", language=lang, confidence=0.75)

    return ExtractedTurn(intent="unclear", language=lang, confidence=0.4)


# ---------- LLM Providers ----------

def _estimate_cost_inr(provider: str, prompt_tokens: int, completion_tokens: int) -> float:
    in_price, out_price = PROVIDER_PRICING_INR_PER_1M.get(provider, (0.0, 0.0))
    return round((prompt_tokens * in_price + completion_tokens * out_price) / 1_000_000.0, 6)


async def _call_gemini(prompt: str) -> Tuple[Optional[ExtractedTurn], int, int]:
    settings = get_settings()
    if not settings.gemini_api_key:
        return None, 0, 0
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=settings.gemini_api_key)
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.0,
                response_mime_type="application/json",
                response_schema=ExtractedTurn,
            ),
        )
        raw_text = (response.text or "").strip()
        if not raw_text:
            return None, 0, 0
        parsed = ExtractedTurn.model_validate_json(raw_text)
        usage = getattr(response, "usage_metadata", None)
        p_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        c_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        return parsed, p_tok, c_tok
    except Exception as exc:
        logger.warning("Gemini extraction failed, will attempt fallback: %s", type(exc).__name__)
        return None, 0, 0


async def _call_groq(prompt: str) -> Tuple[Optional[ExtractedTurn], int, int]:
    settings = get_settings()
    if not settings.groq_api_key:
        return None, 0, 0
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.groq_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.groq_model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            if resp.status_code != 200:
                logger.warning("Groq returned HTTP %d", resp.status_code)
                return None, 0, 0
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            parsed = ExtractedTurn.model_validate(json.loads(content))
            usage = data.get("usage", {})
            return (
                parsed,
                int(usage.get("prompt_tokens", 0) or 0),
                int(usage.get("completion_tokens", 0) or 0),
            )
    except Exception as exc:
        logger.warning("Groq fallback failed: %s", type(exc).__name__)
        return None, 0, 0


async def extract_turn_structured(
    masked_text: str,
    *,
    reason_code: str,
    default_lang: str,
    has_pending_action: bool,
    pending_summary: Optional[str] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Extract intent and slots using Gemini -> Groq fallback -> rule parser.

    IMPORTANT: Caller MUST pass PII-masked text in `masked_text`!
    """
    # Fast-path deterministic checks for strict legal/safety invariants (0 latency, 100% reliable)
    if is_stop_message(masked_text):
        return {
            "extracted": ExtractedTurn(intent="opt_out", language=detect_language(masked_text, default_lang), confidence=1.0),
            "provider": "rules",
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cost_inr": 0.0,
        }

    settings = get_settings()
    if use_llm and (settings.gemini_api_key or settings.groq_api_key):
        user_prompt = json.dumps(
            {
                "reason_code": reason_code,
                "default_language": default_lang,
                "has_pending_confirmation": has_pending_action,
                "pending_action_summary": pending_summary or "",
                "customer_message_masked": masked_text,
            },
            ensure_ascii=False,
        )

        # 1. Primary: Gemini
        parsed, p_tok, c_tok = await _call_gemini(user_prompt)
        if parsed is not None:
            return {
                "extracted": parsed,
                "provider": "gemini",
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "cost_inr": _estimate_cost_inr("gemini", p_tok, c_tok),
            }

        # 2. Fallback: Groq
        parsed, p_tok, c_tok = await _call_groq(user_prompt)
        if parsed is not None:
            return {
                "extracted": parsed,
                "provider": "groq",
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "cost_inr": _estimate_cost_inr("groq", p_tok, c_tok),
            }

    # 3. Deterministic offline fallback
    fallback = rule_based_extract(
        masked_text,
        default_lang=default_lang,
        has_pending_action=has_pending_action,
        reason_code=reason_code,
    )
    return {
        "extracted": fallback,
        "provider": "rules",
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cost_inr": 0.0,
    }
