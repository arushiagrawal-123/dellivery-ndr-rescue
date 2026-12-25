"""Tests for reversible PII masking, log redaction, STOP opt-out, and anti-promise guardrails."""

from __future__ import annotations

import logging

from backend.safety import (
    PIIRedactingFilter,
    PIIVault,
    enforce_no_promise_guardrail,
    is_stop_message,
)


def test_reversible_pii_vault_masks_and_unmasks():
    vault = PIIVault(
        customer_name="Priya Nair",
        customer_phone="9876543210",
        customer_email="priya@example.com",
        address_line1="42, Indiranagar 2nd Stage",
    )
    raw = "Hi I am Priya Nair, call 9876543210 or 9123456789, email priya@example.com, at 42, Indiranagar 2nd Stage"
    masked = vault.mask(raw)

    assert "Priya Nair" not in masked
    assert "9876543210" not in masked
    assert "9123456789" not in masked
    assert "priya@example.com" not in masked
    assert "42, Indiranagar 2nd Stage" not in masked
    assert "<CUSTOMER_NAME>" in masked

    unmasked = vault.unmask(masked)
    assert unmasked == raw


def test_log_redacting_filter_strips_phone_and_email():
    f = PIIRedactingFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Customer phone 9876543210 email test@foo.in",
        args=(),
        exc_info=None,
    )
    f.filter(record)
    assert "9876543210" not in record.msg
    assert "test@foo.in" not in record.msg
    assert "<PHONE_REDACTED>" in record.msg
    assert "<EMAIL_REDACTED>" in record.msg


def test_stop_detection_strict_and_multilingual():
    assert is_stop_message("STOP") is True
    assert is_stop_message("  stop. ") is True
    assert is_stop_message("stop bhejna band karo") is True
    assert is_stop_message("मैसेज बंद करो") is True
    assert is_stop_message("Please deliver tomorrow morning") is False


def test_no_promise_guardrail_blocks_promises_and_allows_refusals():
    safe_out, triggered = enforce_no_promise_guardrail("We will give you 10% off to keep this order!", "en")
    assert triggered is True
    assert "10%" not in safe_out

    safe_out2, triggered2 = enforce_no_promise_guardrail("You will get a full refund tomorrow.", "en")
    assert triggered2 is True
    assert "not able to offer" in safe_out2.lower()

    refusal = "I'm not able to offer any discount or refund on this order."
    safe_out3, triggered3 = enforce_no_promise_guardrail(refusal, "en")
    assert triggered3 is False
    assert safe_out3 == refusal
