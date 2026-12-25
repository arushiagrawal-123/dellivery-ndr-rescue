"""Tests for idempotent write-back and GET reconciliation on dropped responses."""

from __future__ import annotations

import httpx
import pytest

from backend.models import TimelineEvent, WritebackLedger
from backend.services.writeback import WritebackService
from backend.tms_client import SlidingWindowRateLimiter, TMSClient, compute_idempotency_key


@pytest.mark.asyncio
async def test_dropped_response_reconciles_with_get_without_duplicate_post(db_session, sample_shipment):
    post_calls = []
    get_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_calls
        if request.method == "POST" and request.url.path.endswith("/reattempt"):
            post_calls.append(
                {
                    "idempotency_key": request.headers.get("Idempotency-Key"),
                    "body": request.content.decode("utf-8"),
                }
            )
            # Simulate TMS accepting the write and dropping the HTTP response!
            raise httpx.ReadTimeout("Connection dropped after server commit")

        if request.method == "GET" and request.url.path == f"/v1/shipments/{sample_shipment.awb}":
            get_calls += 1
            return httpx.Response(
                200,
                json={
                    "awb": sample_shipment.awb,
                    "status": "open",
                    "timeline": [
                        {
                            "type": "reattempt_scheduled",
                            "data": {"date": "2026-12-28", "slot": "evening"},
                        }
                    ],
                },
            )
        return httpx.Response(404)

    tms = TMSClient(
        base_url="https://mock.tms.local",
        api_key="test-key",
        transport=httpx.MockTransport(handler),
        rate_limiter=SlidingWindowRateLimiter(max_requests=28, window_seconds=1.0),
    )
    wb = WritebackService(tms_client=tms)
    payload = {"date": "2026-12-28", "slot": "evening", "note": "Customer confirmed"}

    result = await wb.execute(
        db_session,
        awb=sample_shipment.awb,
        action="reattempt",
        payload=payload,
        api_key="test-key",
    )

    assert result["ok"] is True
    assert result["reconciled"] is True
    assert result["status"] == "reconciled_succeeded"
    assert len(post_calls) == 1  # MUST NOT send a duplicate POST!
    assert get_calls == 1
    assert post_calls[0]["idempotency_key"] == compute_idempotency_key(
        sample_shipment.awb, "reattempt", payload
    )

    ledger = db_session.query(WritebackLedger).filter_by(awb=sample_shipment.awb).first()
    assert ledger is not None
    assert ledger.reconciled is True
    assert ledger.status == "reconciled_succeeded"

    # Calling execute again with same payload must dedupe completely (0 more HTTP calls)
    result2 = await wb.execute(
        db_session,
        awb=sample_shipment.awb,
        action="reattempt",
        payload=payload,
        api_key="test-key",
    )
    assert result2["ok"] is True
    assert result2["deduped"] is True
    assert len(post_calls) == 1

    events = [e.event_type for e in db_session.query(TimelineEvent).all()]
    assert "writeback_initiated" in events
    assert "writeback_reconciled" in events
    assert "writeback_deduped" in events
