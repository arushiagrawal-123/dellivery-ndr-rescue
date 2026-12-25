# Discovery Note — Dellivery NDR Rescue Pilot

**Prepared for:** Ritu Malhotra (Head of Last-Mile Operations, Dellivery)
**Date:** Day 1 of 5-Day Forward Deployed Engineering Placement
**Sources:** `data/client_brief.md` and `data/kickoff_transcript.md`

---

## 1. Context & Problem Statement

Roughly **18% of Dellivery's cash-on-delivery (COD) shipments fail on the first delivery attempt**, generating a Non-Delivery Report (NDR). Each Return-to-Origin (RTO) costs the D2C brand **₹150–₹200 in two-way freight**, and elevated RTO rates are causing brands to churn.

Today, the **40-person NDR desk in Gurugram** manually calls customers off spreadsheets. They reach only **~35% of NDR customers**, frequently **after the courier has already marked the shipment for return**, leaving salvageable orders unrescued.

---

## 2. Users & Stakeholders

| Stakeholder | Role | Primary Need |
|---|---|---|
| **Ritu Malhotra** | Head of Last-Mile Operations | Cut RTO rate, hit <₹10 cost per rescued shipment for Finance, clear Friday demo showing rescue metrics |
| **Fatima** | NDR Desk Lead | Visibility into every chat, ability to jump in/take over angry or complex cases, multilingual coverage (Hinglish, Hindi, Tamil, English), anti-spam (1 reminder max) |
| **Karan** | TMS Engineer | Respect 30 RPM legacy rate limit, poll paginated feed (webhooks drop), prevent duplicate re-attempts via `Idempotency-Key`, validate pincodes before address writes |
| **Gurugram NDR Desk (40 agents)** | Manual exceptions team | Focus only on non-replies after 1 reminder, escalations, and human takeovers instead of dialing spreadsheets |
| **D2C Brands** | Paying clients (e.g. boAt, Bewakoof, Mamaearth, Plum, Snitch) | Lower RTO losses; strict prohibition on unauthorized discounts, refunds, or free-delivery promises |
| **End Customers** | COD shoppers | Fast, polite chat outreach in their preferred script/language; easy slot/address/prepaid fixes; instant `STOP` opt-out |

---

## 3. Today's Manual Process vs. Target Pilot Flow

1. **Today:** Failed attempt → appears in TMS → exported to spreadsheet → Gurugram desk dials ~35% too late → missed cutoffs → courier marks RTO. Some past incidents included double-booked re-attempts (penalising couriers) and an agent offering an unauthorized 10% discount (billed back by the brand).
2. **Pilot Target:** NDR ingested via paginated polling (`GET /v1/ndr`, 50/page) → AI reaches customer on chat **within 30 minutes** in their language → collects & **confirms** fix (slot, address with validated pincode, prepaid switch, or RTO) → **idempotent** TMS write-back → desk monitors live and takes over any conversation.

---

## 4. Success Metrics

| Metric | Baseline | 4-Week Pilot Target | Notes |
|---|---|---|---|
| **RTO rate (pilot brands)** | 31% | **< 24%** | Primary brand-retention KPI |
| **Re-attempt success rate** | — | **> 70%** | Depends on clean slot/address/pincode confirmation |
| **Median time to resolve** | Spreadsheet lag (often past cutoff) | **< 2 hours** | Outreach within 30 minutes of failed attempt |
| **Freight saved per rescue** | ₹0 | **₹150–₹200 / RTO** | Midpoint **₹175 / rescued shipment** shown in Ops Console |
| **AI cost per rescued shipment** | Manual desk labor | **< ₹10.00** | Required for Ritu's finance narrative; Gemini free tier = ₹0 (paid-tier equiv. ≪ ₹1) |
| **Safety & compliance** | Past 10% discount incident | **100%** | Zero PII in AI logs, 100% STOP compliance, zero unauthorized promises |

---

## 5. Five-Day Pilot Scope & Explicit Non-Scope

### In Scope (Days 1–5)
- **Resilient TMS Integration:** Paginated `GET /v1/ndr` polling, `< 30 RPM` rate limiter (`429` + `Retry-After`), 5xx exponential backoff, `GET /v1/pincodes/{pincode}` pre-check, and `Idempotency-Key` + GET reconciliation on write-backs (`/reattempt`, `/address`, `/payment-mode`, `/rto`, `/opt-out`).
- **Multilingual Chat Agent:** Failure-reason-aware openings and replies in **English, Hinglish (Roman script), Hindi (Devanagari), and Tamil script**. Handles slot rescheduling (today to +3 days IST, no Sundays), complete address updates (`line1`, `landmark`, 6-digit pincode), COD→prepaid switch, refusal/"not ordered"→RTO, polite abuse close, off-topic redirect, and exactly **one** reminder on silence.
- **Safety & Compliance:** Reversible PII masking before LLM calls & logs, hard `STOP` opt-out calling `/opt-out`, output guardrail blocking discount/refund/compensation promises, and confirm-before-write gate.
- **Ops Console & Live Sandbox Chat:** KPI dashboard, filterable queue, transcript viewer, vertical timeline + ledger, Human Takeover toggle, Send Reminder button, Brand Config editor, and WhatsApp-style sandbox tester.
- **Eval Harness & Automated Tests:** Full measurement over `sample_conversations.jsonl` (300 conversations) + unit/integration test suite.

### Out of Scope (Deferred Post-Pilot)
- Production WhatsApp Business API (BSP) template approval and live carrier SMS billing (sandbox chat used for Friday demo).
- Live payment gateway checkout hosting (TMS sends the payment link on `payment-mode: prepaid`).
- Real-time Twilio PSTN voice dialing (Twilio-ready stub + call log shipped; live credentials deferred).
- Automated ERP/billing reconciliation for brand disputes and multi-tenant RBAC/SSO.

---

## 6. Key Risks & Mitigations

| Risk | Impact | Mitigation Built into Pilot |
|---|---|---|
| **Flaky TMS drops HTTP response after committing write** | Double-booked re-attempt; courier penalty | Persist local `writeback_ledger` first, send deterministic SHA-256 `Idempotency-Key`, and reconcile with `GET /v1/shipments/{awb}` **before** retrying any timeout/5xx |
| **Legacy 30 RPM rate limit & dropped webhooks** | Throttling / missed NDRs | Sliding-window limiter capped at **28 RPM/key**, honor `Retry-After`, rely on paginated polling as source of truth |
| **PII leaking into third-party AI prompts/logs** | Legal / privacy breach | `PIIVault` replaces name, phone, email, address with reversible placeholders prior to LLM calls; `PIIRedactingFilter` strips phones/emails from all logs |
| **Unauthorized discounts / refunds** | Brand bills Dellivery (happened last year) | Intent handler refuses demands + sentence-level output guardrail blocks refund/discount/cashback/free-delivery promises |
| **Messaging after `STOP`** | Legal liability | Deterministic pre-LLM `STOP` check (plus Hindi/Hinglish/Tamil opt-out phrases) triggers `/opt-out` and permanently blocks replies, ops sends, reminders, and voice calls |
| **Wrong / truncated pincode on address update** | Failed re-attempt & rejected TMS write | Local 6-digit regex check + `GET /v1/pincodes/{pincode}` serviceability check (cached, graceful fallback) before confirming |
| **Sunday or out-of-window re-attempt date** | Rejected courier run | Deterministic IST (`Asia/Kolkata`) validator restricts dates to `[today, today+3]`, rejects Sundays, and suggests next valid date |
| **Abusive or "never ordered" customers** | Escalations / churn | De-escalate calmly without arguing, offer ops email, close politely (no write-back on abuse); confirm RTO cleanly if customer insists they never ordered |
