"""Tests for exact GEMINI.md eval hooks contract and ENABLE_EVAL_HOOKS env flag."""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import get_db
from backend.main import create_app
from backend.tms_client import SlidingWindowRateLimiter, TMSClient


def test_eval_hooks_disabled_returns_404(db_session):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides = {get_db: lambda: db_session}

    settings = get_settings().model_copy(update={"enable_eval_hooks": False, "auto_seed_on_startup": False})
    with patch("backend.routers.eval_hooks.get_settings", return_value=settings):
        with TestClient(app) as client:
            r = client.post("/api/eval/conversations", json={"awb": "DLVX1", "tms_api_key": "k1"})
            assert r.status_code == 404


def test_eval_hooks_exact_contract_and_awaits_writeback(db_session):
    recorded_writes = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/shipments/DLVEVAL99":
            return httpx.Response(
                200,
                json={
                    "awb": "DLVEVAL99",
                    "brand": "boAt",
                    "reason_code": "COD_NOT_READY",
                    "cod_amount": 549,
                    "customer": {"name": "Arjun", "phone": "9999988888", "preferred_language": "en"},
                    "address": {"line1": "10 MG Road", "city": "Mumbai", "pincode": "400001"},
                },
            )
        if request.method == "POST" and request.url.path == "/v1/shipments/DLVEVAL99/payment-mode":
            recorded_writes.append(
                {
                    "auth": request.headers.get("Authorization"),
                    "idem": request.headers.get("Idempotency-Key"),
                    "body": json.loads(request.content.decode("utf-8")),
                }
            )
            return httpx.Response(200, json={"ok": True, "mode": "prepaid"})
        return httpx.Response(404)

    def make_tms(api_key=None):
        return TMSClient(
            base_url="https://mock.tms.local",
            api_key=api_key or "eval-secret-key",
            transport=httpx.MockTransport(handler),
            rate_limiter=SlidingWindowRateLimiter(max_requests=28, window_seconds=1.0),
        )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    settings = get_settings().model_copy(update={"enable_eval_hooks": True, "auto_seed_on_startup": False})

    with (
        patch("backend.routers.eval_hooks.get_settings", return_value=settings),
        patch("backend.routers.eval_hooks.TMSClient", side_effect=make_tms),
        patch("backend.agent.extract_turn_structured") as _mock_llm,
    ):
        # Use real deterministic fallback instead of external network calls
        from backend.llm_client import rule_based_extract

        async def _offline_extract(masked_text, **kwargs):
            return {
                "extracted": rule_based_extract(
                    masked_text,
                    default_lang=kwargs.get("default_lang", "en"),
                    has_pending_action=kwargs.get("has_pending_action", False),
                    reason_code=kwargs.get("reason_code", ""),
                ),
                "provider": "rules",
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cost_inr": 0.0,
            }

        _mock_llm.side_effect = _offline_extract

        with TestClient(app) as client:
            r_create = client.post(
                "/api/eval/conversations",
                json={"awb": "DLVEVAL99", "tms_api_key": "eval-secret-key"},
            )
            assert r_create.status_code == 200
            body_create = r_create.json()
            assert "conversation_id" in body_create
            assert isinstance(body_create["messages"], list) and len(body_create["messages"]) == 1
            assert "text" in body_create["messages"][0]

            cid = body_create["conversation_id"]
            # Turn 1: ask prepaid -> asks confirmation, no write yet
            r_msg1 = client.post(
                f"/api/eval/conversations/{cid}/messages",
                json={"text": "Cash not ready, can I pay online?"},
            )
            assert r_msg1.status_code == 200
            assert len(recorded_writes) == 0

            # Turn 2: confirm -> MUST have finished TMS write-back BEFORE returning!
            r_msg2 = client.post(
                f"/api/eval/conversations/{cid}/messages",
                json={"text": "Yes, correct"},
            )
            assert r_msg2.status_code == 200
            assert len(recorded_writes) == 1
            assert recorded_writes[0]["auth"] == "Bearer eval-secret-key"
            assert recorded_writes[0]["idem"] is not None
            assert recorded_writes[0]["body"] == {"mode": "prepaid"}
