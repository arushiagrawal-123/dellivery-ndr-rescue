"""IST (Asia/Kolkata) date validation and re-attempt slot helpers.

Enforces the invariant: re-attempts may only be scheduled from today (0)
up to 3 days ahead (3) in IST, and NEVER on a Sunday.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional, Tuple

try:
    from zoneinfo import ZoneInfo

    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # pragma: no cover - fallback when tzdata missing
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")  # type: ignore[assignment]


VALID_SLOTS = ("morning", "afternoon", "evening")

SLOT_LABELS = {
    "en": {"morning": "morning (9 AM–1 PM)", "afternoon": "afternoon (1 PM–5 PM)", "evening": "evening (5 PM–9 PM)"},
    "hinglish": {"morning": "subah (9 AM–1 PM)", "afternoon": "dopahar (1 PM–5 PM)", "evening": "shaam (5 PM–9 PM)"},
    "hi": {"morning": "सुबह (9 AM–1 PM)", "afternoon": "दोपहर (1 PM–5 PM)", "evening": "शाम (5 PM–9 PM)"},
    "ta": {"morning": "காலை (9 AM–1 PM)", "afternoon": "மதியம் (1 PM–5 PM)", "evening": "மாலை (5 PM–9 PM)"},
}

DAY_NAMES_HI = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]
DAY_NAMES_TA = ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"]


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist(reference: Optional[datetime] = None) -> date:
    if reference is None:
        return now_ist().date()
    if reference.tzinfo is None:
        return reference.replace(tzinfo=timezone.utc).astimezone(IST).date()
    return reference.astimezone(IST).date()


def is_sunday(d: date) -> bool:
    return d.weekday() == 6


def next_valid_reattempt_date(start_date: date, reference_today: Optional[date] = None) -> Optional[date]:
    """Return the first non-Sunday date >= start_date within [today, today+3]."""
    ref = reference_today or today_ist()
    max_date = ref + timedelta(days=3)
    candidate = max(start_date, ref)
    while candidate <= max_date:
        if not is_sunday(candidate):
            return candidate
        candidate += timedelta(days=1)
    # If start_date was day+3 and Sunday, return nearest earlier valid date or None
    fallback = ref + timedelta(days=2)
    while fallback >= ref:
        if not is_sunday(fallback):
            return fallback
        fallback -= timedelta(days=1)
    return None


def validate_reattempt_date(
    target_date: date, reference_today: Optional[date] = None
) -> Tuple[bool, Optional[str], Optional[date]]:
    """Validate that target_date is in [today_ist, today_ist + 3] and NOT a Sunday.

    Returns (is_valid, reason_code, suggested_valid_date).
    """
    ref = reference_today or today_ist()
    delta = (target_date - ref).days

    if delta < 0:
        return False, "past_date", next_valid_reattempt_date(ref, ref)
    if delta > 3:
        max_date = ref + timedelta(days=3)
        suggested = max_date if not is_sunday(max_date) else next_valid_reattempt_date(ref, ref)
        return False, "beyond_window", suggested
    if is_sunday(target_date):
        suggested = next_valid_reattempt_date(target_date + timedelta(days=1), ref)
        return False, "sunday_not_allowed", suggested
    return True, None, target_date


def resolve_reattempt_date(
    day_offset: Optional[int] = None,
    date_iso: Optional[str] = None,
    reference_today: Optional[date] = None,
) -> Tuple[Optional[date], bool, Optional[str], Optional[date]]:
    """Resolve and validate a target re-attempt date from offset or ISO string.

    Returns (requested_date, is_valid, error_reason, suggested_date).
    """
    ref = reference_today or today_ist()
    requested: Optional[date] = None

    if date_iso:
        try:
            requested = date.fromisoformat(date_iso.strip()[:10])
        except ValueError:
            return None, False, "invalid_format", next_valid_reattempt_date(ref + timedelta(days=1), ref)
    elif day_offset is not None:
        requested = ref + timedelta(days=int(day_offset))
    else:
        return None, False, "missing_date", next_valid_reattempt_date(ref + timedelta(days=1), ref)

    valid, reason, suggested = validate_reattempt_date(requested, ref)
    return requested, valid, reason, suggested


def list_valid_dates(reference_today: Optional[date] = None) -> list[date]:
    """List all valid non-Sunday re-attempt dates from today to today+3 (IST)."""
    ref = reference_today or today_ist()
    return [
        ref + timedelta(days=offset)
        for offset in range(4)
        if not is_sunday(ref + timedelta(days=offset))
    ]


def format_date_human(d: date, language: str = "en") -> str:
    """Format a date cleanly for customer-facing messages."""
    if language == "hi":
        return f"{DAY_NAMES_HI[d.weekday()]}, {d.strftime('%d/%m/%Y')}"
    if language == "ta":
        return f"{DAY_NAMES_TA[d.weekday()]}, {d.strftime('%d/%m/%Y')}"
    return d.strftime("%a, %d %b %Y")


def format_slot_human(slot: str, language: str = "en") -> str:
    labels = SLOT_LABELS.get(language, SLOT_LABELS["en"])
    return labels.get(slot, slot)
