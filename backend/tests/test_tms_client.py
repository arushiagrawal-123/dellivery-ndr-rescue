"""Tests for resilient TMS client: rate limiting, 429 Retry-After, 5xx retries, pagination, pincode check."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from backend.tms_client import SlidingWindowRateLimiter, TMSClient


@pytest.mark.asyncio
async def test_pagination_stops_when_next_page_null():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        calls.append(page)
        if page == 1:
            return httpx.Response(
                200,
                json={"items": [{"awb": "A1"}, {"awb": "A2"}], "next_page": 2},
            )
        return httpx.Response(
            200,
            json={"items": [{"awb": "A3"}], "next_page": None},
        )

    client = TMSClient(
        base_url="https://mock.tms.local",
        api_key="k-test",
        transport=httpx.MockTransport(handler),
        rate_limiter=SlidingWindowRateLimiter(max_requests=28, window_seconds=1.0),
    )
    items = await client.list_all_ndrs(status="open", per_page=50)
    assert [i["awb"] for i in items] == ["A1", "A2", "A3"]
    assert calls == [1, 2]


@pytest.mark.asyncio
async def test_retries_on_5xx_and_honors_429_retry_after():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "flaky"})
        if attempts == 2:
            return httpx.Response(429, headers={"Retry-After": "0.5"}, json={"error": "rate limited"})
        return httpx.Response(200, json={"awb": "DLV1", "status": "open"})

    client = TMSClient(
        base_url="https://mock.tms.local",
        api_key="k-test",
        max_retries=3,
        transport=httpx.MockTransport(handler),
        rate_limiter=SlidingWindowRateLimiter(max_requests=28, window_seconds=1.0),
    )
    data = await client.get_shipment("DLV1")
    assert data["awb"] == "DLV1"
    assert attempts == 3


@pytest.mark.asyncio
async def test_rate_limiter_enforces_strictly_below_30_rpm():
    limiter = SlidingWindowRateLimiter(max_requests=35, window_seconds=0.3)
    # Hard ceiling capped at 29 (< 30 RPM)
    assert limiter.max_requests == 29

    small_limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=0.25)
    t0 = asyncio.get_running_loop().time()
    await small_limiter.acquire("key-a")
    await small_limiter.acquire("key-a")
    await small_limiter.acquire("key-a")
    elapsed = asyncio.get_running_loop().time() - t0
    assert elapsed >= 0.2


@pytest.mark.asyncio
async def test_pincode_check_validates_caches_and_rejects_bad_format(db_session):
    hits = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        pin = request.url.path.split("/")[-1]
        return httpx.Response(200, json={"pincode": pin, "serviceable": pin != "999999", "city": "Bengaluru"})

    client = TMSClient(
        base_url="https://mock.tms.local",
        api_key="k-test",
        transport=httpx.MockTransport(handler),
        rate_limiter=SlidingWindowRateLimiter(max_requests=28, window_seconds=1.0),
    )

    # 5-digit truncated pincode rejected locally without hitting TMS
    bad = await client.check_pincode_serviceability("41102", db=db_session)
    assert bad["valid_format"] is False
    assert bad["serviceable"] is False
    assert hits == 0

    # First lookup hits TMS
    ok1 = await client.check_pincode_serviceability("560038", db=db_session)
    assert ok1["serviceable"] is True
    assert ok1["source"] == "tms"
    assert hits == 1

    # Second lookup served from DB cache
    ok2 = await client.check_pincode_serviceability("560038", db=db_session)
    assert ok2["serviceable"] is True
    assert ok2["source"].startswith("cache:")
    assert hits == 1

    # Unserviceable pincode returns False
    unserv = await client.check_pincode_serviceability("999999", db=db_session)
    assert unserv["valid_format"] is True
    assert unserv["serviceable"] is False
    assert hits == 2


@pytest.mark.asyncio
async def test_pincode_check_falls_back_gracefully_on_tms_error(db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "down"})

    client = TMSClient(
        base_url="https://mock.tms.local",
        api_key="k-test",
        max_retries=0,
        transport=httpx.MockTransport(handler),
        rate_limiter=SlidingWindowRateLimiter(max_requests=28, window_seconds=1.0),
    )
    res = await client.check_pincode_serviceability("400013", db=db_session)
    assert res["valid_format"] is True
    assert res["serviceable"] is True
    assert res["source"] == "fallback_tms_error"
