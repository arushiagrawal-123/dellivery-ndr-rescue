"""Resilient async client for the Dellivery TMS sandbox API.

Strictly follows data/tms_api_docs.md:
- Auth: Authorization: Bearer <key> (supports per-request key override)
- Rate limit: < 30 RPM per key (sliding window, default 28 RPM) + honors 429 Retry-After
- Retries with exponential backoff + jitter on 5xx, timeouts, and transport errors
- Pagination helper for GET /v1/ndr stopping when next_page is null
- Deterministic Idempotency-Key header (sha256 of awb + action + canonical payload)
- Pincode serviceability check GET /v1/pincodes/{pincode} with caching & graceful fallback
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Deque, Dict, List, Optional

import httpx
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models import PincodeCache

logger = logging.getLogger(__name__)

PINCODE_RE = re.compile(r"^[1-9]\d{5}$")


class TMSError(Exception):
    """Base error for TMS API failures."""

    def __init__(self, message: str, status_code: Optional[int] = None, response_body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body


class TMSRetryableError(TMSError):
    """Raised on timeout, connection drop, 429 exhaustion, or 5xx after retries."""


def canonical_json(payload: Dict[str, Any]) -> str:
    """Serialize payload canonically for deterministic idempotency hashing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_idempotency_key(awb: str, action: str, payload: Dict[str, Any]) -> str:
    """Deterministic SHA-256 idempotency key from awb + action + canonical payload."""
    raw = f"{awb.strip()}|{action.strip()}|{canonical_json(payload)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SlidingWindowRateLimiter:
    """Async per-key sliding-window rate limiter enforcing < 30 RPM."""

    def __init__(self, max_requests: int = 28, window_seconds: float = 60.0) -> None:
        self.max_requests = max(1, min(max_requests, 29))  # hard ceiling < 30 RPM
        self.window_seconds = window_seconds
        self._timestamps: Dict[str, Deque[float]] = {}
        self._blocked_until: Dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, key: str) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                blocked = self._blocked_until.get(key, 0.0)
                if blocked > now:
                    wait_for = blocked - now
                else:
                    bucket = self._timestamps.setdefault(key, deque())
                    while bucket and (now - bucket[0]) >= self.window_seconds:
                        bucket.popleft()
                    if len(bucket) < self.max_requests:
                        bucket.append(now)
                        return
                    wait_for = self.window_seconds - (now - bucket[0]) + 0.05
            await asyncio.sleep(min(wait_for, 10.0))

    async def penalize(self, key: str, retry_after_seconds: float) -> None:
        async with self._lock:
            target = time.monotonic() + max(0.5, retry_after_seconds)
            existing = self._blocked_until.get(key, 0.0)
            self._blocked_until[key] = max(existing, target)


# Module-level limiter shared across requests inside the process
_shared_rate_limiter = SlidingWindowRateLimiter(
    max_requests=get_settings().tms_rate_limit_rpm, window_seconds=60.0
)


def parse_retry_after(header_value: Optional[str]) -> float:
    if not header_value:
        return 2.0
    try:
        return max(0.5, float(header_value.strip()))
    except ValueError:
        return 2.0


class TMSClient:
    """Async resilient client for Dellivery's TMS API."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        max_retries: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        rate_limiter: Optional[SlidingWindowRateLimiter] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.default_api_key = api_key if api_key is not None else settings.tms_api_key
        self.max_retries = max_retries if max_retries is not None else settings.tms_max_retries
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else settings.tms_timeout_seconds
        self.rate_limiter = rate_limiter or _shared_rate_limiter
        self._transport = transport

    def _headers(self, api_key: Optional[str] = None, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        token = (api_key or self.default_api_key or "").strip()
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        api_key: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        require_auth: bool = True,
        retry_on_error: bool = True,
    ) -> Dict[str, Any]:
        token = (api_key or self.default_api_key or "").strip()
        if require_auth and not token:
            raise TMSError("TMS API key is required but not configured.", status_code=401)

        limiter_key = hashlib.sha256((token or "anon").encode("utf-8")).hexdigest()[:16]
        url = f"{self.base_url}{path}"
        headers = self._headers(api_key=token, idempotency_key=idempotency_key)
        max_attempts = (self.max_retries + 1) if retry_on_error else 1

        last_exc: Optional[Exception] = None
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self._transport
        ) as client:
            for attempt in range(max_attempts):
                await self.rate_limiter.acquire(limiter_key)
                try:
                    resp = await client.request(
                        method=method,
                        url=url,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    logger.warning(
                        "TMS %s %s transport failure on attempt %d/%d: %s",
                        method,
                        path,
                        attempt + 1,
                        max_attempts,
                        type(exc).__name__,
                    )
                    if attempt + 1 >= max_attempts:
                        raise TMSRetryableError(
                            f"TMS network/timeout error on {method} {path}: {exc}"
                        ) from exc
                    await self._backoff(attempt)
                    continue

                if resp.status_code == 429:
                    retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                    await self.rate_limiter.penalize(limiter_key, retry_after)
                    logger.warning(
                        "TMS 429 rate limited on %s %s; honoring Retry-After=%.2fs",
                        method,
                        path,
                        retry_after,
                    )
                    if attempt + 1 >= max_attempts:
                        raise TMSRetryableError(
                            f"TMS rate limit exhausted on {method} {path}",
                            status_code=429,
                        )
                    await asyncio.sleep(min(retry_after, 10.0))
                    continue

                if resp.status_code >= 500:
                    body = self._safe_json(resp)
                    logger.warning(
                        "TMS %s %s returned HTTP %d on attempt %d/%d",
                        method,
                        path,
                        resp.status_code,
                        attempt + 1,
                        max_attempts,
                    )
                    if attempt + 1 >= max_attempts:
                        raise TMSRetryableError(
                            f"TMS 5xx error ({resp.status_code}) on {method} {path}",
                            status_code=resp.status_code,
                            response_body=body,
                        )
                    await self._backoff(attempt)
                    continue

                if resp.status_code >= 400:
                    body = self._safe_json(resp)
                    raise TMSError(
                        f"TMS client error ({resp.status_code}) on {method} {path}",
                        status_code=resp.status_code,
                        response_body=body,
                    )

                return self._safe_json(resp)

        raise TMSRetryableError(f"TMS request failed unexpectedly: {last_exc}")

    @staticmethod
    async def _backoff(attempt: int) -> None:
        base = min(4.0, 0.35 * (2 ** attempt))
        jitter = random.uniform(0.05, 0.35)
        await asyncio.sleep(base + jitter)

    @staticmethod
    def _safe_json(resp: httpx.Response) -> Dict[str, Any]:
        if not resp.content:
            return {}
        try:
            data = resp.json()
            return data if isinstance(data, dict) else {"data": data}
        except ValueError:
            return {"raw": resp.text}

    # ---------- Sandbox Provisioning & Testing ----------

    async def create_sandbox_tenant(self, name: str) -> Dict[str, Any]:
        """POST /v1/sandbox/tenants {"name"}"""
        return await self._request(
            "POST",
            "/v1/sandbox/tenants",
            json_body={"name": name},
            require_auth=False,
        )

    async def create_sandbox_ndr(
        self,
        *,
        reason_code: str,
        language: str,
        customer_name: str,
        api_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """POST /v1/sandbox/ndr {"reason_code","language","customer_name"}"""
        return await self._request(
            "POST",
            "/v1/sandbox/ndr",
            json_body={
                "reason_code": reason_code,
                "language": language,
                "customer_name": customer_name,
            },
            api_key=api_key,
        )

    async def register_webhook(self, url: str, api_key: Optional[str] = None) -> Dict[str, Any]:
        """POST /v1/webhooks {"url"}"""
        return await self._request(
            "POST",
            "/v1/webhooks",
            json_body={"url": url},
            api_key=api_key,
        )

    # ---------- Read Endpoints ----------

    async def list_ndr_page(
        self,
        *,
        status: Optional[str] = "open",
        page: int = 1,
        per_page: int = 50,
        awb: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """GET /v1/ndr?status=open|closed&page=1&per_page=50 (or ?awb=)."""
        params: Dict[str, Any] = {"page": page, "per_page": min(per_page, 50)}
        if status:
            params["status"] = status
        if awb:
            params["awb"] = awb
        return await self._request("GET", "/v1/ndr", params=params, api_key=api_key)

    async def iter_ndr_events(
        self,
        *,
        status: Optional[str] = "open",
        per_page: int = 50,
        max_pages: Optional[int] = None,
        api_key: Optional[str] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """Yield NDR items across paginated GET /v1/ndr until next_page is null."""
        page = 1
        pages_fetched = 0
        while True:
            data = await self.list_ndr_page(
                status=status, page=page, per_page=per_page, api_key=api_key
            )
            items = data.get("items") or data.get("data") or data.get("results") or []
            for item in items:
                yield item

            pages_fetched += 1
            next_page = data.get("next_page")
            if next_page is None or (max_pages is not None and pages_fetched >= max_pages):
                break
            page = int(next_page)

    async def list_all_ndrs(
        self,
        *,
        status: Optional[str] = "open",
        per_page: int = 50,
        max_pages: Optional[int] = None,
        api_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        async for item in self.iter_ndr_events(
            status=status, per_page=per_page, max_pages=max_pages, api_key=api_key
        ):
            results.append(item)
        return results

    async def get_shipment(self, awb: str, api_key: Optional[str] = None) -> Dict[str, Any]:
        """GET /v1/shipments/{awb}"""
        return await self._request("GET", f"/v1/shipments/{awb}", api_key=api_key)

    async def get_pincode(self, pincode: str, api_key: Optional[str] = None) -> Dict[str, Any]:
        """GET /v1/pincodes/{pincode}"""
        return await self._request("GET", f"/v1/pincodes/{pincode}", api_key=api_key)

    async def check_pincode_serviceability(
        self,
        pincode: str,
        *,
        db: Optional[Session] = None,
        api_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Validate 6-digit Indian pincode format, check DB cache, and call TMS with graceful fallback."""
        clean = re.sub(r"\D", "", str(pincode or ""))
        if not PINCODE_RE.match(clean):
            return {
                "pincode": str(pincode or "").strip(),
                "valid_format": False,
                "serviceable": False,
                "source": "format_validation",
                "reason": "Pincode must be a valid 6-digit Indian pincode.",
            }

        settings = get_settings()
        if db is not None:
            cached = db.get(PincodeCache, clean)
            if cached is not None:
                checked_at = cached.checked_at
                if checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - checked_at).total_seconds()
                if age < settings.pincode_cache_ttl_seconds:
                    return {
                        "pincode": clean,
                        "valid_format": True,
                        "serviceable": cached.serviceable,
                        "city": cached.city,
                        "state": cached.state,
                        "source": f"cache:{cached.source}",
                        "raw": cached.raw_response,
                    }

        token = (api_key or self.default_api_key or "").strip()
        if not token:
            return {
                "pincode": clean,
                "valid_format": True,
                "serviceable": True,
                "source": "fallback_no_key",
                "reason": "TMS key not set; format validated locally.",
            }

        try:
            data = await self.get_pincode(clean, api_key=token)
            serviceable = bool(
                data.get("serviceable", data.get("is_serviceable", data.get("cod_available", True)))
            )
            city = data.get("city")
            state = data.get("state")
            if db is not None:
                record = db.get(PincodeCache, clean)
                if record is None:
                    record = PincodeCache(
                        pincode=clean,
                        serviceable=serviceable,
                        city=city,
                        state=state,
                        raw_response=data,
                        source="tms",
                        checked_at=datetime.now(timezone.utc),
                    )
                    db.add(record)
                else:
                    record.serviceable = serviceable
                    record.city = city
                    record.state = state
                    record.raw_response = data
                    record.source = "tms"
                    record.checked_at = datetime.now(timezone.utc)
                db.commit()
            return {
                "pincode": clean,
                "valid_format": True,
                "serviceable": serviceable,
                "city": city,
                "state": state,
                "source": "tms",
                "raw": data,
            }
        except TMSError as exc:
            logger.warning("Pincode check failed for %s: %s", clean, exc)
            if exc.status_code == 404:
                return {
                    "pincode": clean,
                    "valid_format": True,
                    "serviceable": False,
                    "source": "tms_404",
                    "reason": "Pincode not found / not serviceable in TMS.",
                }
            # Graceful fallback when TMS is temporarily unavailable
            return {
                "pincode": clean,
                "valid_format": True,
                "serviceable": True,
                "source": "fallback_tms_error",
                "reason": "TMS pincode service temporarily unavailable; format verified.",
            }

    # ---------- Write Endpoints (single attempt; orchestration handled by WritebackService) ----------

    async def post_action_once(
        self,
        *,
        awb: str,
        action: str,
        payload: Dict[str, Any],
        idempotency_key: str,
        api_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a single POST write to TMS with Idempotency-Key (no blind retry)."""
        endpoint_map = {
            "reattempt": f"/v1/shipments/{awb}/reattempt",
            "address": f"/v1/shipments/{awb}/address",
            "payment-mode": f"/v1/shipments/{awb}/payment-mode",
            "rto": f"/v1/shipments/{awb}/rto",
            "opt-out": f"/v1/shipments/{awb}/opt-out",
        }
        if action not in endpoint_map:
            raise ValueError(f"Unsupported TMS write action: {action}")
        return await self._request(
            "POST",
            endpoint_map[action],
            json_body=payload,
            api_key=api_key,
            idempotency_key=idempotency_key,
            retry_on_error=False,  # WritebackService reconciles with GET before any retry!
        )

    async def schedule_reattempt(
        self,
        awb: str,
        date_str: str,
        slot: str,
        note: str = "",
        *,
        api_key: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = {"date": date_str, "slot": slot, "note": note}
        key = idempotency_key or compute_idempotency_key(awb, "reattempt", payload)
        return await self.post_action_once(
            awb=awb, action="reattempt", payload=payload, idempotency_key=key, api_key=api_key
        )

    async def update_address(
        self,
        awb: str,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        *,
        api_key: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        key = idempotency_key or compute_idempotency_key(awb, "address", payload)
        return await self.post_action_once(
            awb=awb, action="address", payload=payload, idempotency_key=key, api_key=api_key
        )

    async def switch_to_prepaid(
        self,
        awb: str,
        *,
        api_key: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = {"mode": "prepaid"}
        key = idempotency_key or compute_idempotency_key(awb, "payment-mode", payload)
        return await self.post_action_once(
            awb=awb, action="payment-mode", payload=payload, idempotency_key=key, api_key=api_key
        )

    async def mark_rto(
        self,
        awb: str,
        reason: str,
        *,
        api_key: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = {"reason": reason}
        key = idempotency_key or compute_idempotency_key(awb, "rto", payload)
        return await self.post_action_once(
            awb=awb, action="rto", payload=payload, idempotency_key=key, api_key=api_key
        )

    async def opt_out(
        self,
        awb: str,
        *,
        api_key: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        key = idempotency_key or compute_idempotency_key(awb, "opt-out", payload)
        return await self.post_action_once(
            awb=awb, action="opt-out", payload=payload, idempotency_key=key, api_key=api_key
        )
