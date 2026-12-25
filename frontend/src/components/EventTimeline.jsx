import React from "react";
import {
  Activity,
  Bell,
  CheckCircle2,
  Database,
  Hand,
  MapPin,
  PhoneCall,
  RefreshCw,
  ShieldAlert,
  ShieldBan,
  XCircle,
} from "lucide-react";
import { formatISTDateTime } from "../api";

const EVENT_ICON = {
  conversation_started: { icon: Activity, color: "bg-indigo-100 text-indigo-600" },
  ndr_created: { icon: Database, color: "bg-sky-100 text-sky-600" },
  pincode_checked: { icon: MapPin, color: "bg-cyan-100 text-cyan-700" },
  writeback_initiated: { icon: RefreshCw, color: "bg-amber-100 text-amber-700" },
  writeback_succeeded: { icon: CheckCircle2, color: "bg-emerald-100 text-emerald-700" },
  writeback_reconciled: { icon: ShieldAlert, color: "bg-teal-100 text-teal-700" },
  writeback_deduped: { icon: ShieldAlert, color: "bg-slate-200 text-slate-700" },
  writeback_failed: { icon: XCircle, color: "bg-rose-100 text-rose-700" },
  reminder_sent: { icon: Bell, color: "bg-sky-100 text-sky-700" },
  opt_out_completed: { icon: ShieldBan, color: "bg-slate-900 text-white" },
  guardrail_no_promise: { icon: ShieldAlert, color: "bg-rose-100 text-rose-700" },
  human_takeover_toggled: { icon: Hand, color: "bg-amber-100 text-amber-700" },
  ops_message_sent: { icon: Hand, color: "bg-amber-100 text-amber-700" },
  voice_escalation: { icon: PhoneCall, color: "bg-violet-100 text-violet-700" },
};

function fmtTime(iso) {
  return formatISTDateTime(iso);
}

export default function EventTimeline({ conversation }) {
  if (!conversation) {
    return (
      <div className="flex h-full items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white p-6 text-center text-xs text-slate-400">
        Shipment event timeline &amp; write-back ledger will appear here.
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="border-b border-slate-200 px-3.5 py-2.5">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
          Event Timeline &amp; Write-Backs
        </h3>
        <p className="text-[11px] text-slate-400">
          {conversation.timeline.length} events · Est. AI cost ₹
          {Number(conversation.estimated_cost_inr || 0).toFixed(4)}
        </p>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-3.5">
        {/* Vertical Event Timeline */}
        <ol className="relative space-y-3 border-l border-slate-200 pl-4">
          {conversation.timeline.map((ev) => {
            const meta = EVENT_ICON[ev.event_type] || {
              icon: Activity,
              color: "bg-slate-100 text-slate-600",
            };
            const Icon = meta.icon;
            return (
              <li key={ev.id} className="relative">
                <span
                  className={`absolute -left-[25px] top-0.5 flex h-5 w-5 items-center justify-center rounded-full ring-2 ring-white ${meta.color}`}
                >
                  <Icon className="h-2.5 w-2.5" />
                </span>
                <div className="text-[11px] font-semibold text-slate-800">{ev.summary}</div>
                <div className="mt-0.5 flex items-center gap-2 text-[10px] text-slate-400">
                  <span className="uppercase">{ev.actor}</span>
                  <span>·</span>
                  <span>{fmtTime(ev.created_at)}</span>
                </div>
              </li>
            );
          })}
        </ol>

        {/* Idempotent Write-Back Ledger */}
        {conversation.writebacks.length > 0 && (
          <div className="border-t border-slate-100 pt-3">
            <h4 className="mb-2 text-[11px] font-bold uppercase tracking-wider text-slate-600">
              Write-Back Ledger (Idempotent)
            </h4>
            <div className="space-y-2">
              {conversation.writebacks.map((wb) => (
                <div
                  key={wb.id}
                  className="rounded-lg border border-slate-200 bg-slate-50 p-2 text-[11px]"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-slate-800">
                      POST /{wb.action}
                    </span>
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[9px] font-bold uppercase ${
                        wb.status.includes("succeeded")
                          ? "bg-emerald-100 text-emerald-700"
                          : wb.status === "failed"
                          ? "bg-rose-100 text-rose-700"
                          : "bg-amber-100 text-amber-700"
                      }`}
                    >
                      {wb.status}
                    </span>
                  </div>
                  <div className="mt-1 truncate font-mono text-[10px] text-slate-500">
                    Key: {wb.idempotency_key.slice(0, 20)}…
                  </div>
                  <div className="mt-0.5 text-[10px] text-slate-400">
                    Attempts: {wb.attempts} {wb.reconciled ? "· Reconciled via GET" : ""}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Voice Call Logs */}
        {conversation.voice_calls.length > 0 && (
          <div className="border-t border-slate-100 pt-3">
            <h4 className="mb-2 text-[11px] font-bold uppercase tracking-wider text-violet-700">
              Voice Escalation Logs
            </h4>
            <div className="space-y-2">
              {conversation.voice_calls.map((vc) => (
                <div
                  key={vc.id}
                  className="rounded-lg border border-violet-200 bg-violet-50/60 p-2 text-[11px]"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold text-violet-900">{vc.call_sid}</span>
                    <span className="rounded bg-violet-200 px-1.5 py-0.5 text-[9px] font-bold uppercase text-violet-800">
                      {vc.status}
                    </span>
                  </div>
                  <p className="mt-1 text-[10px] leading-snug text-violet-800/80">
                    {vc.script_preview}
                  </p>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
