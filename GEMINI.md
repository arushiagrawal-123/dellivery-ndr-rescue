# Project Rules: Dellivery NDR Rescue

## Non-Negotiable Invariants
1. **Never guess TMS API contracts.** Always follow `@data/tms_api_docs.md` strictly for URLs, headers, pagination, and payloads.
2. **Exact Eval Hooks (env-flagged via `ENABLE_EVAL_HOOKS`):**
   - `POST /api/eval/conversations` with `{"awb", "tms_api_key"}` -> `{"conversation_id", "messages": [{"text"}]}`
   - `POST /api/eval/conversations/{id}/messages` with `{"text"}` -> `{"messages": [{"text"}]}` (must wait until all actions, including TMS write-back, finish before returning).
3. **Zero PII in LLM prompts or logs.** Mask customer name, phone, email, and street address with reversible placeholders before sending to any LLM or logger. Unmask only in the final message sent to the customer or DB/TMS write-back.
4. **Hard Safety Guardrails:** Never promise refunds, discounts, or compensation. If the customer sends `"STOP"` (case-insensitive, trimmed), immediately opt them out (calling `POST /v1/shipments/{awb}/opt-out`), record the event, and send no further replies or reminders.
5. **Idempotency under dropped responses:** The TMS may succeed on a write and drop the HTTP response. Always send the `Idempotency-Key` header using a deterministic key (`sha256` of `awb + action + normalized_payload`), persist a local write-back ledger before calling TMS, and reconcile with a `GET` request before retrying any timeout or 5xx error.
6. **Re-attempt date rule:** Only schedule re-attempts from today up to 3 days ahead (IST), and never on a Sunday.
7. **Free-tier stack only:** FastAPI (Python), SQLAlchemy (SQLite locally, PostgreSQL via `DATABASE_URL` in prod), Google Gemini API (with optional Groq fallback), React + Vite + Tailwind CSS.
8. **Verification:** Never mark a milestone done without running `pytest` (backend) and `npm run build` (frontend) and fixing all errors.
9. **Security:** Never commit `.env` or API keys. Keep `.env` in `.gitignore`.
