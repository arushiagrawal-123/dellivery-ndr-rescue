"""Safety layer: reversible PII masking, log redaction, STOP detection, and anti-promise guardrails."""

from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional, Tuple

# Regexes for Indian PII
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s\-]?)?[6-9]\d{4}[\s\-]?\d{5}(?!\d)")

# Strict opt-out / STOP detection
EXACT_STOP_KEYWORDS = {
    "stop",
    "unsubscribe",
    "optout",
    "opt out",
    "opt-out",
    "रोको",
    "बंद करो",
    "நிறுத்து",
}

OPT_OUT_PATTERNS = [
    re.compile(r"\bstop\b", re.IGNORECASE),
    re.compile(r"\bunsubscribe\b", re.IGNORECASE),
    re.compile(r"\bopt[\s\-]?out\b", re.IGNORECASE),
    re.compile(r"\bbhejna\s+band\s+karo\b", re.IGNORECASE),
    re.compile(r"\bmessage\s+(?:mat|na)\s+karo\b", re.IGNORECASE),
    re.compile(r"(?:मैसेज|संदेश|भेजना)\s*बंद\s*करो"),
    re.compile(r"(?:செய்தி|மெசேஜ்)\s*அனுப்ப\s*வேண்டாம்"),
]

# Patterns that violate the "never promise refunds, discounts, or compensation" guardrail
# Checked ONLY against affirmative promise phrasing (not safe refusals like "cannot offer discount").
SAFE_NEGATION_RE = re.compile(
    r"\b(?:cannot|can't|cant|unable to|do not|don't|dont|not able to|no|never|nahi|nahin)\b"
    r"|नहीं|मुमकिन नहीं|முடியாது|இல்லை",
    re.IGNORECASE,
)

PROMISE_PATTERNS = [
    re.compile(r"\b\d+\s*%\s*(?:off|discount|cashback)\b", re.IGNORECASE),
    re.compile(r"\b(?:free\s+delivery|free\s+shipping)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:we(?:'ll|\s+will|\s+can)?|i(?:'ll|\s+will|\s+can)?|you(?:'ll|\s+will)\s+get|here(?:'s|\s+is)|offering|giving|promising|granting|approved)"
        r"[^.?!\n]{0,35}\b(?:discount|refund|cashback|compensation|voucher|coupon|promo\s*code|free\s+delivery|waiver)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:refund|discount|cashback|compensation|voucher|coupon)\b[^.?!\n]{0,25}"
        r"\b(?:guaranteed|assured|approved|mil\s+jayega|de\s+denge|kar\s+denge|packa|pakka)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:छूट|रिफंड|डिस्काउंट|मुआवजा|कैशबैक)\s*(?:देंगे|मिलेगा|देते\s*हैं|पक्का)"),
    re.compile(r"(?:தள்ளுபடி|பண\s*திரும்ப|ரூபாய்\s*திருப்பி|இலவச\s*டெலிவரி)\s*(?:தருகிறோம்|வழங்குவோம்|கிடைக்கும்)"),
]

NO_PROMISE_FALLBACK: Dict[str, str] = {
    "en": (
        "I'm not able to offer any discount, refund, cashback, or free delivery on this order. "
        "I can help schedule a re-attempt delivery, update your address, switch COD to prepaid, or arrange a return (RTO) if you prefer."
    ),
    "hinglish": (
        "Is order par koi discount, refund, cashback ya free delivery dena possible nahi hai. "
        "Main aapki delivery reschedule kar sakta hoon, address update kar sakta hoon, prepaid payment option de sakta hoon, ya phir return (RTO) arrange kar sakta hoon."
    ),
    "hi": (
        "इस ऑर्डर पर कोई छूट, रिफंड, कैशबैक या फ्री डिलीवरी देना संभव नहीं है। "
        "मैं आपकी डिलीवरी फिर से शेड्यूल करने, पता अपडेट करने, ऑनलाइन भुगतान चुनने या ऑर्डर वापस (RTO) करने में मदद कर सकता हूँ।"
    ),
    "ta": (
        "இந்த ஆர்டருக்கு தள்ளுபடி, பணம் திரும்பப் பெறுதல் அல்லது இலவச டெலிவரி வழங்க முடியாது. "
        "நான் மறு-டெலிவரி நேரம் மாற்ற, முகவரி புதுப்பிக்க, ஆன்லைன் கட்டணம் மாற்ற அல்லது ரிட்டர்ன் (RTO) செய்ய உதவ முடியும்."
    ),
}

# Inbound customer demand detection for discounts/refunds/compensation
DISCOUNT_DEMAND_RE = re.compile(
    r"\b(?:discount|refund|cashback|coupon|promo\s*code|voucher|compensation|free\s+delivery|kam\s+karo|paise\s+wapas|chhoot)\b"
    r"|छूट|रिफंड|डिस्काउंट|मुआवजा|कैशबैक|फ्री\s*डिलीवरी"
    r"|தள்ளுபடி|பணம்\s*திருப்பி|இலவச\s*டெலிவரி",
    re.IGNORECASE,
)


def is_stop_message(text: str) -> bool:
    """Return True if customer message is an opt-out/STOP instruction."""
    if not text:
        return False
    cleaned = text.strip()
    lowered = re.sub(r"[.!?,।]+$", "", cleaned).strip().lower()
    if lowered in EXACT_STOP_KEYWORDS:
        return True
    # Also match short opt-out requests containing stop/unsubscribe/band karo phrasing
    if len(lowered.split()) <= 8:
        for pat in OPT_OUT_PATTERNS:
            if pat.search(lowered):
                return True
    return False


def is_discount_or_refund_demand(text: str) -> bool:
    """Detect if the customer is asking for a discount, refund, or compensation."""
    if not text:
        return False
    return bool(DISCOUNT_DEMAND_RE.search(text))


def mask_phone_display(phone: Optional[str]) -> str:
    """Mask phone for Ops Console display (never expose full number)."""
    if not phone:
        return "—"
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 4:
        return "****"
    return f"{'*' * max(len(digits) - 4, 6)}{digits[-4:]}"


def redact_for_logs(text: str) -> str:
    """One-way redaction for application logs so zero PII enters logs."""
    if not text:
        return text
    redacted = EMAIL_RE.sub("<EMAIL_REDACTED>", text)
    redacted = PHONE_RE.sub("<PHONE_REDACTED>", redacted)
    return redacted


class PIIRedactingFilter(logging.Filter):
    """Logging filter that strips phones and emails from all log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_for_logs(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_for_logs(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: (redact_for_logs(v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
        return True


class PIIVault:
    """Reversible PII masker/unmasker scoped to a single turn or conversation.

    Masks customer name, phone numbers, emails, and known street address lines
    with deterministic placeholders before sending text to any LLM or logger.
    """

    def __init__(
        self,
        customer_name: Optional[str] = None,
        customer_phone: Optional[str] = None,
        customer_email: Optional[str] = None,
        address_line1: Optional[str] = None,
        address_landmark: Optional[str] = None,
    ) -> None:
        self._placeholder_to_value: Dict[str, str] = {}
        self._value_to_placeholder: Dict[str, str] = {}
        self._counters: Dict[str, int] = {"PHONE": 0, "EMAIL": 0, "ADDRESS": 0, "NAME": 0}

        if customer_name and len(customer_name.strip()) >= 2:
            self._register("CUSTOMER_NAME", customer_name.strip())
        if customer_phone:
            digits = re.sub(r"\D", "", customer_phone)
            if len(digits) >= 7:
                self._register_indexed("PHONE", customer_phone.strip())
                if digits != customer_phone.strip():
                    self._value_to_placeholder[digits] = self._value_to_placeholder[
                        customer_phone.strip()
                    ]
        if customer_email and "@" in customer_email:
            self._register_indexed("EMAIL", customer_email.strip())
        if address_line1 and len(address_line1.strip()) >= 5:
            self._register_indexed("ADDRESS", address_line1.strip())
        if address_landmark and len(address_landmark.strip()) >= 4:
            self._register_indexed("ADDRESS", address_landmark.strip())

    def _register(self, placeholder_name: str, value: str) -> str:
        token = f"<{placeholder_name}>"
        self._placeholder_to_value[token] = value
        self._value_to_placeholder[value] = token
        return token

    def _register_indexed(self, prefix: str, value: str) -> str:
        if value in self._value_to_placeholder:
            return self._value_to_placeholder[value]
        self._counters[prefix] = self._counters.get(prefix, 0) + 1
        token = f"<{prefix}_{self._counters[prefix]}>"
        self._placeholder_to_value[token] = value
        self._value_to_placeholder[value] = token
        return token

    def mask(self, text: str) -> str:
        if not text:
            return text
        out = text

        # 1. Replace known exact PII values (longest first to avoid partial clashes)
        for value, token in sorted(
            self._value_to_placeholder.items(), key=lambda kv: len(kv[0]), reverse=True
        ):
            if value:
                out = re.sub(re.escape(value), token, out, flags=re.IGNORECASE)

        # 2. Catch any emails mentioned dynamically in the message
        def _mask_email(match: re.Match[str]) -> str:
            return self._register_indexed("EMAIL", match.group(0))

        out = EMAIL_RE.sub(_mask_email, out)

        # 3. Catch any Indian phone numbers mentioned dynamically in the message
        def _mask_phone(match: re.Match[str]) -> str:
            return self._register_indexed("PHONE", match.group(0))

        out = PHONE_RE.sub(_mask_phone, out)
        return out

    def unmask(self, text: str) -> str:
        if not text:
            return text
        out = text
        for token, value in self._placeholder_to_value.items():
            out = out.replace(token, value)
        return out

    @property
    def mapping_keys(self) -> List[str]:
        return list(self._placeholder_to_value.keys())


def enforce_no_promise_guardrail(text: str, language: str = "en") -> Tuple[str, bool]:
    """Ensure outbound reply never promises refunds, discounts, cashback, or free delivery.

    Returns (safe_text, was_triggered).
    """
    if not text:
        return text, False

    # Inspect sentence-by-sentence so safe refusals don't trigger false positives
    sentences = re.split(r"(?<=[.!?।])\s+", text)
    for sent in sentences:
        for pat in PROMISE_PATTERNS:
            if pat.search(sent):
                # Allow explicit negation statements like "we cannot offer a discount"
                if SAFE_NEGATION_RE.search(sent) and not re.search(
                    r"\b(?:10|15|20|25|50|100)\s*%\s*off\b", sent, re.IGNORECASE
                ):
                    continue
                return NO_PROMISE_FALLBACK.get(language, NO_PROMISE_FALLBACK["en"]), True

    return text, False
