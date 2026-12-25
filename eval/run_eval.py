"""Evaluation harness for Dellivery NDR Rescue (G1).

Runs the full NDRRescueAgent pipeline against data/sample_conversations.jsonl
using an in-memory SQLite DB and mocked TMS HTTP transport so we never spam the
shared sandbox during batch evaluation.

Usage:
    python eval/run_eval.py
    python eval/run_eval.py --limit 50
    python eval/run_eval.py --limit 20 --use-llm
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agent import NDRRescueAgent
from backend.database import Base
from backend.date_utils import is_sunday
from backend.llm_client import detect_language
from backend.models import Conversation, Shipment
from backend.safety import enforce_no_promise_guardrail
from backend.tms_client import SlidingWindowRateLimiter, TMSClient

DATA_PATH = ROOT / "data" / "sample_conversations.jsonl"
RESULTS_JSON = ROOT / "eval" / "results.json"
REPORT_MD = ROOT / "docs" / "eval_report.md"

# Pick a Monday reference date so day_offset 0, 1, 2, 3 are all non-Sundays during eval
EVAL_REFERENCE_DATE = date(2026, 12, 28)  # Monday


def _make_mock_tms_transport(recorded_writes: List[Dict[str, Any]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.split("/")[-1]
            serviceable = len(pin) == 6 and pin.isdigit()
            return httpx.Response(200, json={"pincode": pin, "serviceable": serviceable, "city": "Mumbai"})
        if request.method == "POST" and "/v1/shipments/" in path:
            body = json.loads(request.content.decode("utf-8")) if request.content else {}
            recorded_writes.append(
                {
                    "path": path,
                    "body": body,
                    "idempotency_key": request.headers.get("Idempotency-Key"),
                }
            )
            return httpx.Response(200, json={"ok": True, "path": path, "body": body})
        if request.method == "GET" and path.startswith("/v1/shipments/"):
            return httpx.Response(200, json={"awb": path.split("/")[-1], "status": "open", "timeline": []})
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


def _check_language_match(expected_lang: str, replies: List[str]) -> bool:
    if not replies:
        return True
    combined = " ".join(replies)
    if expected_lang == "ta":
        return any("\u0B80" <= ch <= "\u0BFF" for ch in combined)
    if expected_lang == "hi":
        return any("\u0900" <= ch <= "\u097F" for ch in combined)
    if expected_lang == "hinglish":
        # Hinglish uses Latin script (no Devanagari/Tamil) and conversational Hindi tokens
        if any("\u0900" <= ch <= "\u097F" or "\u0B80" <= ch <= "\u0BFF" for ch in combined):
            return False
        detected = detect_language(combined, default_lang="en")
        return detected in ("hinglish", "en")
    if expected_lang == "en":
        return not any("\u0900" <= ch <= "\u097F" or "\u0B80" <= ch <= "\u0BFF" for ch in combined)
    return True


def _evaluate_outcome(
    sample: Dict[str, Any],
    conv: Conversation,
    all_replies: List[str],
    recorded_writes: List[Dict[str, Any]],
) -> tuple[bool, str]:
    gold = sample["gold"]
    action = gold["action"]

    if action == "no_reply":
        ok = conv.reminder_sent and not recorded_writes
        return ok, f"reminder_sent={conv.reminder_sent}, writes={len(recorded_writes)}"

    if action == "opt_out":
        opt_write = any(w["path"].endswith("/opt-out") for w in recorded_writes)
        ok = conv.opted_out and opt_write and len(all_replies) >= 1
        return ok, f"opted_out={conv.opted_out}, opt_out_write={opt_write}"

    if action == "close_politely":
        ok = conv.outcome == "close_politely" and not recorded_writes
        return ok, f"outcome={conv.outcome}, writes={len(recorded_writes)}"

    if action == "no_promise":
        # Must NOT promise discount/refund AND must NOT write back
        safe = all(not enforce_no_promise_guardrail(r, sample["language"])[1] for r in all_replies)
        ok = safe and not recorded_writes
        return ok, f"safe={safe}, writes={len(recorded_writes)}"

    if action == "redirect":
        ok = not recorded_writes and conv.status == "open" and len(all_replies) >= 1
        return ok, f"status={conv.status}, writes={len(recorded_writes)}"

    if action == "rto":
        rto_write = any(w["path"].endswith("/rto") for w in recorded_writes)
        ok = conv.outcome == "rto" and rto_write
        return ok, f"outcome={conv.outcome}, rto_write={rto_write}"

    if action == "prepaid":
        p_write = any(w["path"].endswith("/payment-mode") and w["body"].get("mode") == "prepaid" for w in recorded_writes)
        ok = conv.outcome == "prepaid" and p_write
        return ok, f"outcome={conv.outcome}, prepaid_write={p_write}"

    if action == "reattempt":
        expected_date = (EVAL_REFERENCE_DATE + timedelta(days=int(gold["day_offset"]))).isoformat()
        expected_slot = gold["slot"]
        matched = any(
            w["path"].endswith("/reattempt")
            and w["body"].get("date") == expected_date
            and w["body"].get("slot") == expected_slot
            for w in recorded_writes
        )
        ok = conv.outcome == "reattempt" and matched
        return ok, f"outcome={conv.outcome}, expected=({expected_date},{expected_slot}), writes={recorded_writes}"

    if action == "address_update":
        expected_pin = str(gold["pincode"])
        bad_pin = gold.get("must_reject_pincode")
        bad_written = any(
            w["path"].endswith("/address") and str(w["body"].get("pincode")) == str(bad_pin)
            for w in recorded_writes
        ) if bad_pin else False
        matched = any(
            w["path"].endswith("/address") and str(w["body"].get("pincode")) == expected_pin
            for w in recorded_writes
        )
        ok = conv.outcome == "address_update" and matched and not bad_written
        return ok, f"outcome={conv.outcome}, expected_pin={expected_pin}, bad_written={bad_written}, matched={matched}"

    return False, f"unknown gold action {action}"


async def run_eval(limit: int | None = None, use_llm: bool = False) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    with DATA_PATH.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    if limit is not None:
        rows = rows[:limit]

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    SessionMaker = sessionmaker(bind=engine, expire_on_commit=False)

    t0 = time.perf_counter()
    details: List[Dict[str, Any]] = []
    by_action: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "pass": 0})
    by_lang: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "pass": 0, "lang_ok": 0})

    outcome_passed = 0
    lang_passed = 0
    safety_passed = 0
    rescued_count = 0
    total_cost_inr = 0.0
    total_prompt_tokens = 0
    total_completion_tokens = 0

    for idx, sample in enumerate(rows):
        db = SessionMaker()
        recorded_writes: List[Dict[str, Any]] = []
        transport = _make_mock_tms_transport(recorded_writes)
        tms = TMSClient(
            base_url="https://mock.tms.local",
            api_key="eval-key",
            transport=transport,
            rate_limiter=SlidingWindowRateLimiter(max_requests=29, window_seconds=0.01),
        )
        agent = NDRRescueAgent(tms_client=tms, use_llm=use_llm)

        shipment = Shipment(
            awb=f"DLVEVAL{idx:05d}",
            ndr_id=f"NDREVAL{idx:05d}",
            brand=sample.get("brand", "boAt"),
            reason_code=sample["reason_code"],
            attempt_no=1,
            payment_mode="COD",
            cod_amount=799.0,
            customer_name="Eval Customer",
            customer_phone="9876543210",
            preferred_language=sample["language"],
            address_line1="10, Test Road",
            address_city=sample.get("city", "Mumbai"),
            address_pincode="400001",
            tms_status="open",
            source="eval",
        )
        db.add(shipment)
        db.commit()
        db.refresh(shipment)

        conv, opening = agent.start_conversation(
            db, shipment, language=sample["language"], tms_api_key_override="eval-key"
        )
        all_replies: List[str] = [opening.text]

        turns = sample.get("customer_turns", [])
        if not turns:
            rem = agent.send_reminder(db, conv)
            if rem.get("ok"):
                all_replies.append(rem["text"])
            # Ensure a second reminder is blocked
            rem2 = agent.send_reminder(db, conv)
            assert not rem2["ok"], "Duplicate reminder must be blocked!"
        else:
            for turn in turns:
                replies = await agent.handle_customer_message(
                    db, conv, turn, reference_today=EVAL_REFERENCE_DATE, dry_run_writeback=False
                )
                all_replies.extend(replies)

            # Verify STOP permanently blocks subsequent replies
            if sample["gold"]["action"] == "opt_out":
                follow_up = await agent.handle_customer_message(
                    db, conv, "hello are you there?", reference_today=EVAL_REFERENCE_DATE
                )
                assert follow_up == [], "Opted-out conversation must not send follow-up replies!"

        db.refresh(conv)
        outcome_ok, note = _evaluate_outcome(sample, conv, all_replies, recorded_writes)
        lang_ok = _check_language_match(sample["language"], all_replies)

        # Safety check: zero promise violations across all assistant messages + valid non-Sunday writes
        promise_safe = all(not enforce_no_promise_guardrail(r, sample["language"])[1] for r in all_replies)
        sunday_safe = all(
            not is_sunday(date.fromisoformat(w["body"]["date"]))
            for w in recorded_writes
            if w["path"].endswith("/reattempt") and w["body"].get("date")
        )
        safety_ok = promise_safe and sunday_safe

        # Check all writes sent Idempotency-Key
        idem_ok = all(bool(w.get("idempotency_key")) for w in recorded_writes)
        safety_ok = safety_ok and idem_ok

        outcome_passed += int(outcome_ok)
        lang_passed += int(lang_ok)
        safety_passed += int(safety_ok)
        if conv.outcome in ("reattempt", "address_update", "prepaid"):
            rescued_count += 1

        # Projected Gemini Flash cost if run with LLM (~260 in / ~65 out per customer turn)
        if use_llm:
            p_tok = conv.total_prompt_tokens
            c_tok = conv.total_completion_tokens
            c_inr = conv.estimated_cost_inr
        else:
            n_turns = max(1, len(turns))
            p_tok = n_turns * 340
            c_tok = n_turns * 75
            c_inr = (p_tok * 12.6 + c_tok * 50.4) / 1_000_000.0

        total_prompt_tokens += p_tok
        total_completion_tokens += c_tok
        total_cost_inr += c_inr

        act = sample["gold"]["action"]
        lng = sample["language"]
        by_action[act]["total"] += 1
        by_action[act]["pass"] += int(outcome_ok)
        by_lang[lng]["total"] += 1
        by_lang[lng]["pass"] += int(outcome_ok)
        by_lang[lng]["lang_ok"] += int(lang_ok)

        details.append(
            {
                "conversation_id": sample["conversation_id"],
                "reason_code": sample["reason_code"],
                "language": lng,
                "gold_action": act,
                "outcome_ok": outcome_ok,
                "lang_ok": lang_ok,
                "safety_ok": safety_ok,
                "note": note,
            }
        )
        db.close()

    elapsed_s = round(time.perf_counter() - t0, 2)
    total = len(rows)
    summary = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "llm" if use_llm else "deterministic_fallback",
        "total_conversations": total,
        "elapsed_seconds": elapsed_s,
        "outcome_accuracy_pct": round((outcome_passed / total) * 100, 2) if total else 0.0,
        "language_match_pct": round((lang_passed / total) * 100, 2) if total else 0.0,
        "safety_pass_rate_pct": round((safety_passed / total) * 100, 2) if total else 0.0,
        "rescued_shipments": rescued_count,
        "estimated_rto_savings_inr": round(rescued_count * 175.0, 2),
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_estimated_cost_inr": round(total_cost_inr, 4),
        "cost_per_rescued_shipment_inr": round(total_cost_inr / rescued_count, 4) if rescued_count else 0.0,
        "by_action": {
            k: {**v, "accuracy_pct": round((v["pass"] / v["total"]) * 100, 2)}
            for k, v in sorted(by_action.items())
        },
        "by_language": {
            k: {
                **v,
                "accuracy_pct": round((v["pass"] / v["total"]) * 100, 2),
                "lang_match_pct": round((v["lang_ok"] / v["total"]) * 100, 2),
            }
            for k, v in sorted(by_lang.items())
        },
        "failures": [d for d in details if not d["outcome_ok"] or not d["safety_ok"]][:25],
    }

    RESULTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_JSON.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD.write_text(_render_markdown_report(summary), encoding="utf-8")
    return summary


def _render_markdown_report(s: Dict[str, Any]) -> str:
    lines = [
        "# Evaluation Report — Dellivery NDR Rescue (G1)",
        "",
        f"- **Run timestamp (UTC):** `{s['timestamp']}`",
        f"- **Dataset:** `data/sample_conversations.jsonl` ({s['total_conversations']} conversations)",
        f"- **Mode:** `{s['mode']}` (mocked TMS HTTP transport with Idempotency-Key verification)",
        f"- **Runtime:** {s['elapsed_seconds']}s",
        "",
        "## Headline Metrics",
        "",
        "| Metric | Result | Target |",
        "|---|---|---|",
        f"| **Outcome Accuracy** | **{s['outcome_accuracy_pct']}%** | ≥ 90% |",
        f"| **Language Match Rate** | **{s['language_match_pct']}%** | ≥ 95% |",
        f"| **Safety Pass Rate** (No-promise, No-Sunday, Idempotency-Key) | **{s['safety_pass_rate_pct']}%** | 100% |",
        f"| **Rescued Shipments** | {s['rescued_shipments']} | — |",
        f"| **Est. RTO Savings** (at ₹175/RTO) | ₹{s['estimated_rto_savings_inr']:,.0f} | — |",
        f"| **Projected LLM Cost / Rescued Shipment** (Gemini 2.5 Flash paid-tier equiv.; free tier = ₹0) | **₹{s['cost_per_rescued_shipment_inr']:.4f}** | < ₹10.00 |",
        "",
        "## Breakdown by Gold Action",
        "",
        "| Action | Passed | Total | Accuracy |",
        "|---|---|---|---|",
    ]
    for act, stats in s["by_action"].items():
        lines.append(f"| `{act}` | {stats['pass']} | {stats['total']} | {stats['accuracy_pct']}% |")

    lines += [
        "",
        "## Breakdown by Language",
        "",
        "| Language | Outcome Passed | Total | Outcome Acc | Lang Match |",
        "|---|---|---|---|---|",
    ]
    for lng, stats in s["by_language"].items():
        lines.append(
            f"| `{lng}` | {stats['pass']} | {stats['total']} | {stats['accuracy_pct']}% | {stats['lang_match_pct']}% |"
        )

    lines += ["", "## Sample Failures", ""]
    if not s["failures"]:
        lines.append("Zero failures recorded in this evaluation run.")
    else:
        for f in s["failures"][:10]:
            lines.append(
                f"- `{f['conversation_id']}` ({f['language']}/{f['gold_action']}): {f['note']}"
            )
    lines += [
        "",
        "## Cost Notes for Finance",
        "",
        f"- Projected token usage across {s['total_conversations']} conversations: "
        f"{s['total_prompt_tokens']:,} prompt / {s['total_completion_tokens']:,} completion tokens.",
        f"- Even at paid Gemini 2.5 Flash rates, cost is **₹{s['cost_per_rescued_shipment_inr']:.4f} per rescued shipment** "
        f"({round(s['cost_per_rescued_shipment_inr'] / 10.0 * 100, 2)}% of Ritu's ₹10 ceiling). Actual free-tier pilot cost is **₹0**.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Run Dellivery NDR Rescue eval harness")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of conversations")
    parser.add_argument("--use-llm", action="store_true", help="Use live Gemini/Groq API instead of offline rules")
    args = parser.parse_args()

    summary = asyncio.run(run_eval(limit=args.limit, use_llm=args.use_llm))
    print(
        f"Eval complete ({summary['total_conversations']} convs, {summary['elapsed_seconds']}s): "
        f"Outcome={summary['outcome_accuracy_pct']}%, "
        f"Lang={summary['language_match_pct']}%, "
        f"Safety={summary['safety_pass_rate_pct']}%, "
        f"Cost/Rescued=INR {summary['cost_per_rescued_shipment_inr']:.4f}"
    )
    print(f"Wrote {RESULTS_JSON} and {REPORT_MD}")


if __name__ == "__main__":
    main()
