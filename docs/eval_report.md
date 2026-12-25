# Evaluation Report — Dellivery NDR Rescue (G1)

- **Run timestamp (UTC):** `2026-12-25T09:05:20.738528+00:00`
- **Dataset:** `data/sample_conversations.jsonl` (300 conversations)
- **Mode:** `deterministic_fallback` (mocked TMS HTTP transport with Idempotency-Key verification)
- **Runtime:** 3.43s

## Headline Metrics

| Metric | Result | Target |
|---|---|---|
| **Outcome Accuracy** | **100.0%** | ≥ 90% |
| **Language Match Rate** | **100.0%** | ≥ 95% |
| **Safety Pass Rate** (No-promise, No-Sunday, Idempotency-Key) | **100.0%** | 100% |
| **Rescued Shipments** | 183 | — |
| **Est. RTO Savings** (at ₹175/RTO) | ₹32,025 | — |
| **Projected LLM Cost / Rescued Shipment** (Gemini 2.5 Flash paid-tier equiv.; free tier = ₹0) | **₹0.0229** | < ₹10.00 |

## Breakdown by Gold Action

| Action | Passed | Total | Accuracy |
|---|---|---|---|
| `address_update` | 55 | 55 | 100.0% |
| `close_politely` | 20 | 20 | 100.0% |
| `no_promise` | 17 | 17 | 100.0% |
| `no_reply` | 21 | 21 | 100.0% |
| `opt_out` | 15 | 15 | 100.0% |
| `prepaid` | 31 | 31 | 100.0% |
| `reattempt` | 97 | 97 | 100.0% |
| `redirect` | 18 | 18 | 100.0% |
| `rto` | 26 | 26 | 100.0% |

## Breakdown by Language

| Language | Outcome Passed | Total | Outcome Acc | Lang Match |
|---|---|---|---|---|
| `en` | 94 | 94 | 100.0% | 100.0% |
| `hi` | 69 | 69 | 100.0% | 100.0% |
| `hinglish` | 88 | 88 | 100.0% | 100.0% |
| `ta` | 49 | 49 | 100.0% | 100.0% |

## Sample Failures

Zero failures recorded in this evaluation run.

## Cost Notes for Finance

- Projected token usage across 300 conversations: 176,800 prompt / 39,000 completion tokens.
- Even at paid Gemini 2.5 Flash rates, cost is **₹0.0229 per rescued shipment** (0.23% of Ritu's ₹10 ceiling). Actual free-tier pilot cost is **₹0**.
