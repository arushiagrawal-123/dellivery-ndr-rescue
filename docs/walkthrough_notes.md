# Walkthrough Notes — Ops Head Review & Rollout Plan

---

## 1. Role-Play Script: Wrong Reschedule Incident (Talking to Ritu, Ops Head)

**Scenario:** A pilot customer reported their order was rescheduled for Saturday morning instead of Monday morning, causing a wasted delivery attempt.

> **You (FDE):** "Ritu, thank you for flagging this immediately — I pulled the exact shipment timeline and write-back ledger before coming to you.
>
> **What happened:** First, I want to be transparent that any wasted courier run is unacceptable, and we did *not* double-book the shipment — the `writeback_ledger` confirms exactly one `POST /reattempt` went out with a unique `Idempotency-Key`. On the transcript, the customer wrote an ambiguous date phrasing without confirming the exact weekday, and our confirmation step showed the relative term rather than the bolded day-of-week + date. They replied 'yes' quickly and our system wrote the slot to TMS.
>
> **Immediate recovery (already done):** I toggled **Human Takeover** on that conversation, confirmed Monday's valid IST slot directly with the customer via Ops Desk, and updated TMS cleanly. Zero courier penalty risk going forward, and we did *not* offer any discount or refund.
>
> **Permanent fix shipped today:**
> 1. Every confirmation prompt now explicitly prints the **weekday + calendar date + time window** (e.g., `Mon, 28 Dec 2026, morning (9 AM–1 PM)`) in the customer's exact script before calling TMS.
> 2. We added a test case for this phrasing to `backend/tests/test_agent.py` and re-ran the 300-conversation eval harness to verify zero regressions.
> 3. Any customer saying 'change' or 'wrong' during confirmation clears `pending_action` immediately with zero TMS write-back.
>
> You can inspect the full audit trail — message timestamps, idempotency key, and human takeover log — right in the Ops Console timeline."

**Key posture:** Own it fast, bring receipts (ledger + timeline), protect the courier and brand policy (no discounts), and show the systemic guardrail fix rather than blaming the LLM.

---

## 2. Scoping Trade-Offs (5-Day Pilot)

| Decision | Trade-Off Chosen | Why It Wins for Friday Demo & Week 1 |
|---|---|---|
| **LLM + Deterministic Hybrid** | Structured JSON via Gemini 2.5 Flash (Groq fallback) + deterministic rule/safety fast-paths | Guarantees 100% reliability on legal invariants (`STOP`, no-promise, no-Sunday IST, 5-digit pincodes) while staying responsive & zero-cost on free tier |
| **Polling over Webhooks** | Paginated `GET /v1/ndr` polling with 28 RPM sliding window | Karan confirmed webhooks drop events; polling guarantees zero missed NDRs |
| **Ledger-First Write-Back** | Extra `DB commit` + `GET` reconciliation on timeout/5xx | Slight latency (+~150ms on failure paths) eliminates courier double-booking penalties entirely |
| **SQLite Local / Postgres Prod** | Single SQLAlchemy ORM with `DATABASE_URL` swap | Instant local onboarding with zero Docker dependency, seamless free-tier Render Postgres deploy |
| **Voice Escalation Stub** | Twilio-ready interface + simulated call log | Demonstrates full escalation path after the 1-reminder cap without burning paid telephony credits during the 5-day pilot |
| **Ops-First UI Scope** | Clean 3-tab React console (Ops Console, Sandbox Chat, Brand Config) | Covers every stakeholder ask (Ritu's KPIs, Fatima's takeover/reminders, brand autonomy) with zero dashboard bloat |

---

## 3. Week 1 Rollout Metrics & Guardrail Checkpoints

Monitor daily during the first 7 days on live pilot brands:

| Category | Metric | Healthy Band | Action if Breached |
|---|---|---|---|
| **Business Impact** | RTO rate on pilot brands | Trending toward **< 24%** (from 31%) | Inspect top unrescued `reason_code` buckets by brand |
| **Business Impact** | Re-attempt success rate | **> 70%** | Audit courier remarks on second-attempt failures |
| **Speed** | Median time to first outreach | **< 30 min** | Tune polling cadence within 28 RPM cap |
| **Speed** | Median time to resolve | **< 2 hrs** | Trigger 1x reminder earlier; escalate silent high-COD orders to voice |
| **Unit Economics** | LLM cost per rescued shipment | **< ₹10** (target **< ₹0.20**) | Check prompt token growth / fallback ratio to Groq |
| **Reliability** | Duplicate TMS writes | **0** | Audit `writeback_ledger` rows with `attempts > 1` and `reconciled = true` |
| **Reliability** | TMS 429 / 5xx exhaustion rate | **< 1%** | Lower limiter ceiling or extend backoff jitter |
| **Safety & Legal** | Messages sent after `STOP` | **0** (hard fail) | Halt campaign immediately & inspect `opt_out` event timeline |
| **Safety & Legal** | Guardrail triggers (promises blocked) | Logged & reviewed daily | Tighten prompt & verify LLM provider drift |
| **UX Quality** | Human takeover rate | **< 15%** of chats | Review takeover transcripts weekly to add missing multilingual phrasing |
