import React from "react";
import { Bell, Hand, Search, ShieldBan } from "lucide-react";
import { formatLang, formatReason, STATUS_STYLES } from "../api";

export default function ShipmentList({
  conversations,
  selectedId,
  onSelect,
  filters,
  onFilterChange,
  loading,
}) {
  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 bg-white shadow-sm">
      {/* Search & Filters */}
      <div className="space-y-2 border-b border-slate-200 p-3">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
          <input
            type="text"
            value={filters.q}
            onChange={(e) => onFilterChange({ ...filters, q: e.target.value })}
            placeholder="Search AWB, customer, city, brand..."
            className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-3 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-400 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-100"
          />
        </div>
        <div className="grid grid-cols-[1fr_1.3fr_0.92fr] gap-1.5">
          <select
            value={filters.status}
            onChange={(e) => onFilterChange({ ...filters, status: e.target.value })}
            className="min-w-0 rounded-md border border-slate-200 bg-white px-1.5 py-1.5 text-[11px] font-medium text-slate-700 focus:border-indigo-400 focus:outline-none"
          >
            <option value="all">All Status</option>
            <option value="open">Open</option>
            <option value="awaiting_confirmation">Confirming</option>
            <option value="resolved">Resolved</option>
            <option value="rto">RTO</option>
            <option value="opted_out">Opted Out</option>
            <option value="escalated">Escalated</option>
            <option value="closed_politely">Closed Politely</option>
          </select>
          <select
            value={filters.reason}
            onChange={(e) => onFilterChange({ ...filters, reason: e.target.value })}
            className="min-w-0 rounded-md border border-slate-200 bg-white px-1.5 py-1.5 text-[11px] font-medium text-slate-700 focus:border-indigo-400 focus:outline-none"
          >
            <option value="all">All Reasons</option>
            <option value="CUSTOMER_NOT_REACHABLE">Not Reachable</option>
            <option value="ADDRESS_ISSUE">Address Issue</option>
            <option value="FUTURE_DELIVERY_REQUESTED">Future Delivery</option>
            <option value="COD_NOT_READY">COD Not Ready</option>
            <option value="CUSTOMER_REFUSED">Refused</option>
          </select>
          <select
            value={filters.language}
            onChange={(e) => onFilterChange({ ...filters, language: e.target.value })}
            className="min-w-0 rounded-md border border-slate-200 bg-white px-1.5 py-1.5 text-[11px] font-medium text-slate-700 focus:border-indigo-400 focus:outline-none"
          >
            <option value="all">All Langs</option>
            <option value="en">English</option>
            <option value="hinglish">Hinglish</option>
            <option value="hi">Hindi (हिन्दी)</option>
            <option value="ta">Tamil (தமிழ்)</option>
          </select>
        </div>
      </div>

      {/* Scrollable Queue */}
      <div className="flex-1 divide-y divide-slate-100 overflow-y-auto">
        {loading && conversations.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-400">Loading NDR queue…</div>
        ) : conversations.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-400">
            No conversations match these filters.
          </div>
        ) : (
          conversations.map((item) => {
            const active = item.id === selectedId;
            return (
              <button
                key={item.id}
                onClick={() => onSelect(item.id)}
                className={`w-full px-3 py-2.5 text-left transition ${
                  active
                    ? "bg-indigo-50/80 ring-1 ring-inset ring-indigo-200"
                    : "hover:bg-slate-50"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-mono text-xs font-semibold text-slate-900">
                    {item.awb}
                  </span>
                  <span
                    className={`shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-medium capitalize ${
                      STATUS_STYLES[item.status] || "bg-slate-50 text-slate-600 border-slate-200"
                    }`}
                  >
                    {item.status.replace(/_/g, " ")}
                  </span>
                </div>
                <div className="mt-0.5 flex items-center justify-between text-[11px] text-slate-600">
                  <span className="truncate font-medium">
                    {item.customer_name} · {item.brand}
                  </span>
                  <span className="shrink-0 font-semibold text-slate-700">
                    ₹{Math.round(item.cod_amount)}
                  </span>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-1">
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                    {formatReason(item.reason_code)}
                  </span>
                  <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                    {formatLang(item.language)}
                  </span>
                  {item.human_takeover && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                      <Hand className="h-2.5 w-2.5" /> Ops
                    </span>
                  )}
                  {item.reminder_sent && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-medium text-sky-700">
                      <Bell className="h-2.5 w-2.5" /> 1x
                    </span>
                  )}
                  {item.opted_out && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-slate-900 px-1.5 py-0.5 text-[10px] font-medium text-white">
                      <ShieldBan className="h-2.5 w-2.5" /> STOP
                    </span>
                  )}
                </div>
                {item.last_message_preview && (
                  <p className="mt-1 line-clamp-1 text-[11px] text-slate-400">
                    {item.last_message_preview}
                  </p>
                )}
              </button>
            );
          })
        )}
      </div>
    </div>
  );
}
