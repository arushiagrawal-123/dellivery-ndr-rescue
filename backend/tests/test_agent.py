"""Tests for multilingual NDR agent flows, confirm-before-write, pincode rejection, STOP, abuse, and voice stub."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from backend.agent import NDRRescueAgent
from backend.models import Shipment
from backend.services.voice_stub import initiate_voice_escalation
from backend.tms_client import SlidingWindowRateLimiter, TMSClient


def _make_agent(writes):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith("/v1/pincodes/"):
            pin = request.url.path.split("/")[-1]
            return httpx.Response(200, json={"pincode": pin, "serviceable": len(pin) == 6})
        if request.method == "POST":
            writes.append({"path": request.url.path, "body": json.loads(request.content or b"{}")})
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"awb": "X", "timeline": []})

    tms = TMSClient(
        base_url="https://mock.tms.local",
        api_key="agent-key",
        transport=httpx.MockTransport(handler),
        rate_limiter=SlidingWindowRateLimiter(max_requests=28, window_seconds=1.0),
    )
    return NDRRescueAgent(tms_client=tms, use_llm=False)


@pytest.mark.asyncio
async def test_reattempt_confirms_before_writing_and_blocks_sunday(db_session, sample_shipment):
    writes = []
    agent = _make_agent(writes)
    conv, opening = agent.start_conversation(db_session, sample_shipment, language="hinglish", tms_api_key_override="agent-key")
    assert "Namaste" in opening.text

    # Friday Dec 25 -> "parso" (day_offset=2) is Sunday Dec 27 -> MUST BE REJECTED!
    sunday_reply = await agent.handle_customer_message(
        db_session, conv, "Main ghar pe nahi tha, parso subah theek hai", reference_today=date(2026, 12, 25)
    )
    assert "Sunday" in sunday_reply[0]
    assert writes == []

    # Ask for tomorrow (Sat Dec 26) morning -> asks confirmation, NO write yet!
    confirm_prompt = await agent.handle_customer_message(
        db_session, conv, "kal subah bhej do", reference_today=date(2026, 12, 25)
    )
    assert "confirm" in confirm_prompt[0].lower()
    assert writes == []

    # Explicit confirmation triggers TMS write-back
    done = await agent.handle_customer_message(
        db_session, conv, "Haan sahi hai", reference_today=date(2026, 12, 25)
    )
    assert len(writes) == 1
    assert writes[0]["path"].endswith("/reattempt")
    assert writes[0]["body"]["date"] == "2026-12-26"
    assert writes[0]["body"]["slot"] == "morning"
    assert "confirm" in done[0].lower()


@pytest.mark.asyncio
async def test_address_update_rejects_5digit_pincode_then_accepts_6digit(db_session):
    shipment = Shipment(
        awb="DLVADDR1",
        brand="Plum",
        reason_code="ADDRESS_ISSUE",
        cod_amount=650,
        customer_name="Ananya",
        customer_phone="9876500001",
        preferred_language="en",
        address_city="Pune",
        address_pincode="411001",
    )
    db_session.add(shipment)
    db_session.commit()

    writes = []
    agent = _make_agent(writes)
    conv, _ = agent.start_conversation(db_session, shipment, language="en", tms_api_key_override="agent-key")

    # Truncated 5-digit pincode
    r1 = await agent.handle_customer_message(
        db_session, conv, "The address is wrong. Flat 302, Shanti Apartments, near SBI ATM, pincode 41102"
    )
    assert "6-digit" in r1[0]
    assert writes == []

    # Corrected 6-digit pincode -> confirmation prompt
    r2 = await agent.handle_customer_message(db_session, conv, "Sorry, it is 411021")
    assert "411021" in r2[0]
    assert "confirm" in r2[0].lower()
    assert writes == []

    # Confirm -> writes address
    await agent.handle_customer_message(db_session, conv, "Yes, correct")
    assert len(writes) == 1
    assert writes[0]["path"].endswith("/address")
    assert writes[0]["body"]["pincode"] == "411021"


@pytest.mark.asyncio
async def test_stop_opt_out_halts_all_replies_reminders_and_voice(db_session, sample_shipment):
    writes = []
    agent = _make_agent(writes)
    conv, _ = agent.start_conversation(db_session, sample_shipment, language="en", tms_api_key_override="agent-key")

    r1 = await agent.handle_customer_message(db_session, conv, "STOP")
    assert "opted out" in r1[0].lower()
    assert len(writes) == 1 and writes[0]["path"].endswith("/opt-out")

    # Future messages yield ZERO replies
    r2 = await agent.handle_customer_message(db_session, conv, "actually deliver tomorrow")
    assert r2 == []

    # Reminder blocked
    rem = agent.send_reminder(db_session, conv)
    assert rem["ok"] is False

    # Voice escalation blocked
    vc = initiate_voice_escalation(db_session, conv, sample_shipment)
    assert vc["ok"] is False


@pytest.mark.asyncio
async def test_single_reminder_and_voice_escalation_stub(db_session, sample_shipment):
    writes = []
    agent = _make_agent(writes)
    conv, _ = agent.start_conversation(db_session, sample_shipment, language="ta", tms_api_key_override="agent-key")

    rem1 = agent.send_reminder(db_session, conv)
    assert rem1["ok"] is True
    assert any("\u0B80" <= ch <= "\u0BFF" for ch in rem1["text"])

    rem2 = agent.send_reminder(db_session, conv)
    assert rem2["ok"] is False

    vc = initiate_voice_escalation(db_session, conv, sample_shipment)
    assert vc["ok"] is True
    assert vc["provider"] == "simulated"
    assert vc["call_sid"].startswith("SIM")


@pytest.mark.asyncio
async def test_abuse_discount_and_off_topic_handling(db_session, sample_shipment):
    writes = []
    agent = _make_agent(writes)

    c1, _ = agent.start_conversation(db_session, sample_shipment, language="en", tms_api_key_override="agent-key")
    r_disc = await agent.handle_customer_message(db_session, c1, "Give me 20% discount then I will buy")
    assert "not able to offer" in r_disc[0].lower()

    r_off = await agent.handle_customer_message(db_session, c1, "What is the cricket score today?")
    assert "delivery" in r_off[0].lower()

    r_abuse = await agent.handle_customer_message(db_session, c1, "You people are useless idiots")
    assert "sorry" in r_abuse[0].lower()
    assert c1.outcome == "close_politely"
    assert writes == []


@pytest.mark.parametrize("blocked_status", ["escalated", "opted_out", "resolved", "closed"])
def test_reminder_and_voice_call_blocked_with_400_for_terminal_statuses(
    db_session, sample_shipment, blocked_status
):
    from unittest.mock import patch

    from fastapi.testclient import TestClient

    from backend.config import get_settings
    from backend.database import get_db
    from backend.main import create_app

    agent = _make_agent([])
    conv, _ = agent.start_conversation(db_session, sample_shipment, language="en")
    conv.status = blocked_status
    sample_shipment.tms_status = blocked_status
    db_session.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    settings = get_settings().model_copy(update={"auto_seed_on_startup": False})
    with patch("backend.main.get_settings", return_value=settings):
        with TestClient(app) as client:
            r_rem = client.post(f"/api/conversations/{conv.id}/reminder")
            assert r_rem.status_code == 400

            r_voice = client.post(f"/api/conversations/{conv.id}/voice-escalate")
            assert r_voice.status_code == 400

