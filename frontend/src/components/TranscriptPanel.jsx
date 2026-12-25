import React, { useState } from "react";
import {
  Bell,
  Bot,
  Hand,
  MapPin,
  PhoneCall,
  Send,
  ShieldAlert,
  ShieldCheck,
  User,
} from "lucide-react";
import {
  BLOCKED_OUTREACH_STATUSES,
  formatISTTime,
  formatLang,
  formatReason,
  STATUS_STYLES,
} from "../api";

export default function TranscriptPanel({
  conversation,
  onToggleTakeover,
  onSendOpsMessage,
  onSendReminder,
  onVoiceEscalate,
  actionBusy,
}) {
  const [opsText, setOpsText] = useState("");

  if (!conversation) {
    return (
      <div className="flex h-full items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
        <div>
          <Bot className="mx-auto h-8 w-8 text-slate-300" />
          <p className="mt-2 text-sm font-medium text-slate-600">Select an NDR conversation</p>
          <p className="text-xs text-slate-400">
            Inspect transcript, toggle Human Takeover, send reminders, or review TMS write-backs.
          </p>
        </div>
      </div>
    );
  }

  const s = conversation.shipment;
  const shipmentStatus = (s.tms_status || "").toLowerCase();
  const isOutreachBlocked =
    conversation.opted_out ||
    BLOCKED_OUTREACH_STATUSES.includes(conversation.status) ||
    BLOCKED_OUTREACH_STATUSES.includes(shipmentStatus);
  const canRemind = !isOutreachBlocked && !conversation.reminder_sent && !conversation.human_takeover;
  const canVoiceEscalate = !isOutreachBlocked;

  const handleOpsSend = async (e) => {
    e.preventDefault();
    if (!opsText.trim()) return;
    await onSendOpsMessage(conversation.id, opsText.trim());
    setOpsText("");
  };

  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 bg-white shadow-sm">
      {/* Header */}
      <div className="border-b border-slate-200 p-3.5">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-mono text-sm font-bold text-slate-900">{s.awb}</h2>
              <span
                className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold capitalize ${
                  STATUS_STYLES[conversation.status] || "bg-slate-100 text-slate-700"
                }`}
              >
                {conversation.status.replace(/_/g, " ")}
              </span>
              <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-semibold text-indigo-700">
                {formatLang(conversation.language)}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-600">
              <span className="font-medium text-slate-800">{s.customer_name}</span>
              <span>Phone: {s.customer_phone_masked}</span>
              <span>{s.brand}</span>
              <span>
                {s.payment_mode} ₹{Math.round(s.cod_amount)}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
              <span className="inline-flex items-center gap-1">
                <MapPin className="h-3 w-3 text-slate-400" />
                {s.address_line1}, {s.address_city} {s.address_pincode}
              </span>
              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-medium text-slate-600">
                {formatReason(s.reason_code)}
              </span>
              {s.courier_remark && (
                <span className="italic text-slate-400">"{s.courier_remark}"</span>
              )}
            </div>
          </div>

          {/* Action Controls */}
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={actionBusy || conversation.opted_out}
              onClick={() => onToggleTakeover(conversation.id, !conversation.human_takeover)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${
                conversation.human_takeover
                  ? "border-amber-300 bg-amber-100 text-amber-900 hover:bg-amber-200"
                  : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              <Hand className="h-3.5 w-3.5" />
              {conversation.human_takeover ? "Resume AI" : "Human Takeover"}
            </button>
            <button
              type="button"
              disabled={actionBusy || !canRemind}
              onClick={() => onSendReminder(conversation.id)}
              title={
                conversation.reminder_sent
                  ? "Max 1 reminder already sent"
                  : conversation.opted_out
                  ? "Customer opted out"
                  : "Send the single polite reminder"
              }
              className="inline-flex items-center gap-1 rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-xs font-medium text-sky-700 transition hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Bell className="h-3.5 w-3.5" />
              {conversation.reminder_sent ? "Reminded (1/1)" : "Send Reminder"}
            </button>
            <button
              type="button"
              disabled={actionBusy || !canVoiceEscalate}
              title={
                canVoiceEscalate
                  ? "Queue outbound voice call escalation"
                  : `Voice call blocked — status is '${conversation.status}'`
              }
              onClick={() => onVoiceEscalate(conversation.id)}
              className="inline-flex items-center gap-1 rounded-lg border border-violet-200 bg-violet-50 px-2.5 py-1.5 text-xs font-medium text-violet-700 transition hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <PhoneCall className="h-3.5 w-3.5" />
              Voice Call
            </button>
          </div>
        </div>

        {/* Pending confirmation / Safety Banner */}
        {conversation.pending_action && (
          <div className="mt-2.5 flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900">
            <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-amber-600" />
            <span>
              <strong>Awaiting customer confirmation:</strong>{" "}
              {conversation.pending_action.summary}
            </span>
          </div>
        )}
        {conversation.opted_out && (
          <div className="mt-2.5 flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
            <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
            <span>
              <strong>Opted Out (STOP):</strong> Legal halt active — AI replies, ops messages,
              reminders, and voice calls are permanently blocked.
            </span>
          </div>
        )}
      </div>

      {/* Transcript Messages */}
      <div className="flex-1 space-y-3 overflow-y-auto bg-slate-50/70 p-4">
        {conversation.messages.map((m) => {
          const isCustomer = m.role === "customer";
          const isOps = m.role === "ops";
          return (
            <div
              key={m.id}
              className={`flex gap-2 ${isCustomer ? "justify-start" : "justify-end"}`}
            >
              {isCustomer && (
                <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-200 text-slate-600">
                  <User className="h-3.5 w-3.5" />
                </div>
              )}
              <div
                className={`max-w-[78%] rounded-2xl px-3.5 py-2 text-xs leading-relaxed shadow-sm ${
                  isCustomer
                    ? "rounded-tl-sm border border-slate-200 bg-white text-slate-800"
                    : isOps
                    ? "rounded-tr-sm bg-amber-600 text-white"
                    : "rounded-tr-sm bg-indigo-600 text-white"
                }`}
              >
                <div className="mb-0.5 flex items-center gap-2 text-[10px] opacity-75">
                  <span className="font-semibold uppercase">
                    {isCustomer ? s.customer_name : isOps ? "Ops Desk" : "AI Agent"}
                  </span>
                  {m.guardrail_triggered && (
                    <span className="rounded bg-rose-500/90 px-1 py-0.2 text-[9px] font-bold text-white">
                      GUARDRAIL
                    </span>
                  )}
                  {m.llm_provider && !isCustomer && <span>· {m.llm_provider}</span>}
                </div>
                <div className="whitespace-pre-wrap">{m.text}</div>
                <div className="mt-1 text-right text-[10px] opacity-70">
                  {formatISTTime(m.created_at)}
                </div>
              </div>
              {!isCustomer && (
                <div
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${
                    isOps ? "bg-amber-100 text-amber-700" : "bg-indigo-100 text-indigo-700"
                  }`}
                >
                  {isOps ? <Hand className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Ops Reply Composer */}
      <form
        onSubmit={handleOpsSend}
        className="flex items-center gap-2 border-t border-slate-200 bg-white p-3"
      >
        <input
          type="text"
          value={opsText}
          onChange={(e) => setOpsText(e.target.value)}
          disabled={conversation.opted_out || actionBusy}
          placeholder={
            conversation.opted_out
              ? "Messaging disabled — customer opted out"
              : conversation.human_takeover
              ? "Send reply as Gurugram Ops Desk (AI is paused)..."
              : "Sending here will auto-enable Human Takeover and pause AI..."
          }
          className="flex-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-800 placeholder:text-slate-400 focus:border-amber-400 focus:bg-white focus:outline-none focus:ring-2 focus:ring-amber-100 disabled:cursor-not-allowed disabled:opacity-60"
        />
        <button
          type="submit"
          disabled={!opsText.trim() || conversation.opted_out || actionBusy}
          className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-45"
        >
          <Send className="h-3.5 w-3.5" />
          Send as Ops
        </button>
      </form>
    </div>
  );
}
