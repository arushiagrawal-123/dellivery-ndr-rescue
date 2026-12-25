"""Tests for IST re-attempt date window (today..today+3) and no-Sunday rule."""

from __future__ import annotations

from datetime import date, datetime, timezone

from backend.date_utils import (
    list_valid_dates,
    resolve_reattempt_date,
    today_ist,
    validate_reattempt_date,
)


def test_today_ist_handles_utc_rollover():
    # 2026-12-25 20:00 UTC == 2026-12-26 01:30 IST
    utc_dt = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    assert today_ist(utc_dt) == date(2026, 12, 26)


def test_sunday_is_rejected_and_monday_suggested():
    # Friday Dec 25, 2026 -> Sunday Dec 27 is day+2 (INVALID), Monday Dec 28 is day+3 (VALID)
    ref_friday = date(2026, 12, 25)
    valid, reason, suggested = validate_reattempt_date(date(2026, 12, 27), ref_friday)
    assert valid is False
    assert reason == "sunday_not_allowed"
    assert suggested == date(2026, 12, 28)

    valid_dates = list_valid_dates(ref_friday)
    assert date(2026, 12, 27) not in valid_dates
    assert valid_dates == [date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 28)]


def test_window_rejects_past_and_beyond_3_days():
    ref_monday = date(2026, 12, 28)
    ok_past, r_past, _ = validate_reattempt_date(date(2026, 12, 27), ref_monday)
    assert ok_past is False and r_past == "past_date"

    ok_far, r_far, _ = validate_reattempt_date(date(2027, 1, 1), ref_monday)
    assert ok_far is False and r_far == "beyond_window"

    req, ok_3, _, _ = resolve_reattempt_date(day_offset=3, reference_today=ref_monday)
    assert ok_3 is True and req == date(2026, 12, 31)
