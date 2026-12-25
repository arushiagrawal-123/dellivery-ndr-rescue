# Dellivery NDR Rescue

A competition-ready, 100% free-tier **Forward Deployed Engineering (FDE)** solution that autonomously rescues Cash-on-Delivery (COD) Non-Delivery Reports (NDRs) over chat in **English, Hinglish, Hindi (Devanagari), and Tamil** — with resilient idempotent TMS write-backs, zero-PII LLM safety, full Ops Console visibility, and measurable ₹ RTO savings.

---

## Architecture

```mermaid
flowchart LR
    subgraph UI["Frontend (React + Vite + Tailwind)"]
        OPS["Ops Console\nKPIs, Filters, Timeline,\nHuman Takeover, Reminders"]
        CHAT["WhatsApp Sandbox Chat\nCreate Sandbox NDR &\nLive Multilingual Chat"]
        BRAND["Brand Config Panel\nTone, Allowed Actions, Langs"]
    end

    subgraph BE["Backend (FastAPI + SQLAlchemy)"]
        API["REST API + Exact Eval Hooks\n/api/eval/conversations*"]
        SAFE["Safety Layer\nReversible PIIVault, STOP,\nNo-Promise Guardrail"]
        AGENT["Multilingual Agent\nIST No-Sunday Dates, Confirm Gate,\n1x Reminder, Voice Escalation Stub"]
        LLM["LLM Router\nGemini 2.5 Flash (google-genai)\n-> Groq Fallback -> Rule Backup"]
        WB["Writeback Service\nLedger-First + GET Reconciliation\n+ Event Timeline"]
        TMS["Resilient TMS Client\n28 RPM Limiter, 429/5xx Backoff,\nPagination, Pincode Cache"]
        DB[("SQLite / PostgreSQL\nshipments, conversations, messages,\ntimeline_events, writeback_ledger,\npincode_cache, brand_configs, voice_calls")]
    end

    EXT["Dellivery TMS Sandbox\nd2fx6o52qv8n2b.cloudfront.net"]

    OPS & CHAT & BRAND --> API
    API --> SAFE --> AGENT
    AGENT --> LLM
    AGENT --> WB --> TMS --> EXT
    API & AGENT & WB --> DB
```

---

## Key Highlights

- **Resilient TMS Client (`backend/tms_client.py`):** Sliding-window rate limiter capped strictly below 30 RPM (`28 RPM`/key), `429` + `Retry-After` compliance, exponential backoff + jitter on 5xx/timeouts, paginated `GET /v1/ndr` stopping when `next_page` is `null`, and cached `GET /v1/pincodes/{pincode}` serviceability checks with graceful fallback.
- **Idempotency Under Dropped Responses (`backend/services/writeback.py`):** Deterministic `Idempotency-Key` (`sha256(awb|action|canonical_payload)`), durable `writeback_ledger` persistence **before** calling TMS, and mandatory `GET /v1/shipments/{awb}` reconciliation before retrying any timeout or 5xx.
- **Multilingual Agent (`backend/agent.py`):** Reason-specific openings and responses in English, Hinglish, Hindi (Devanagari), and Tamil; confirms every detail with the customer **before** writing back; enforces IST `[today, today+3]` no-Sunday rule; rejects truncated/unserviceable pincodes; sends at most **one** reminder; calmly handles abuse, off-topic chatter, "not ordered", and discount demands.
- **Safety & Legal (`backend/safety.py`):** Reversible `PIIVault` masking prior to any LLM call, `PIIRedactingFilter` on logs, instant `"STOP"` opt-out (calling `POST /v1/shipments/{awb}/opt-out` and halting all future messages/reminders/calls), and anti-promise output guardrail blocking refunds/discounts/cashback/free delivery.
- **Exact Eval Hooks (`backend/routers/eval_hooks.py`):** Env-flagged via `ENABLE_EVAL_HOOKS`:
  - `POST /api/eval/conversations` (`{"awb", "tms_api_key"}` → `{"conversation_id", "messages": [{"text"}]}`)
  - `POST /api/eval/conversations/{id}/messages` (`{"text"}` → `{"messages": [{"text"}]}` — awaits all TMS write-backs before returning).
- **Voice Escalation Stub (`backend/services/voice_stub.py`):** Twilio-ready outbound call escalation with simulated live SID/status logging after a customer ignores the single reminder.

---

## Quickstart (Local)

### 1. Environment
Copy `.env.example` to `.env` and fill optional keys (works out-of-the-box locally even without API keys using the deterministic parser & local sandbox fallback):

```bash
cp .env.example .env
```

### 2. Backend
```bash
pip install -r backend/requirements.txt
python -m backend.seed
uvicorn backend.main:app --reload --port 8000
```
API docs: `http://localhost:8000/docs`

### 3. Frontend
```bash
cd frontend
npm install
npm run dev
```
UI: `http://localhost:5173`

---

## Testing & Evaluation

```bash
# Run full backend pytest suite
pytest -v

# Run evaluation harness on all 300 sample conversations
python eval/run_eval.py

# Quick subset or live LLM evaluation
python eval/run_eval.py --limit 50
python eval/run_eval.py --limit 25 --use-llm

# Production frontend build
cd frontend && npm run build
```

Generated reports:
- [docs/discovery.md](docs/discovery.md) — M1 Discovery Note (max 2 pages)
- [docs/eval_report.md](docs/eval_report.md) — G1 Eval Harness Metrics & Breakdown
- [docs/walkthrough_notes.md](docs/walkthrough_notes.md) — Ops-head wrong-reschedule role-play, trade-offs, Week 1 rollout metrics

---

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `TMS_BASE_URL` | `https://d2fx6o52qv8n2b.cloudfront.net` | Dellivery TMS API base URL |
| `TMS_API_KEY` | `""` | Default TMS Bearer key (eval hooks override per request) |
| `TMS_RATE_LIMIT_RPM` | `28` | Per-key rate limit ceiling (strictly `< 30 RPM`) |
| `DATABASE_URL` | `sqlite:///./ndr_rescue.db` | SQLite locally; PostgreSQL URI in production |
| `GEMINI_API_KEY` | `""` | Primary free-tier LLM (`google-genai`) |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model ID |
| `GROQ_API_KEY` | `""` | Optional Groq fallback on Gemini rate limits |
| `GROQ_MODEL` | `llama-3.3-70b-versatile` | Groq fallback model ID |
| `ENABLE_EVAL_HOOKS` | `true` | Enables `/api/eval/conversations*` |
| `CORS_ORIGINS` | `http://localhost:5173` | Comma-separated allowed origins |
| `RTO_COST_INR` | `175` | Midpoint RTO freight cost for savings KPI (₹150–₹200) |
| `VITE_API_URL` | `""` (proxied in dev) | Backend API URL for Vercel frontend deploys |

---

## Free-Tier Deployment

### Backend + PostgreSQL on Render (`render.yaml`)
1. Push repository to GitHub (confirm `.env` is ignored).
2. In Render, choose **New → Blueprint** and select this repo.
3. Fill secret env vars: `TMS_API_KEY`, `GEMINI_API_KEY`, optional `GROQ_API_KEY`, `FRONTEND_URL`, and `CORS_ORIGINS`.
4. Render provisions the free PostgreSQL database and starts `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`.

### Frontend on Vercel (`vercel.json`)
1. Import the repo in Vercel (uses `vercel.json` automatically).
2. Set `VITE_API_URL` to your Render backend URL (e.g., `https://dellivery-ndr-rescue-api.onrender.com`).
3. Deploy and add the Vercel URL to `CORS_ORIGINS` on Render.
