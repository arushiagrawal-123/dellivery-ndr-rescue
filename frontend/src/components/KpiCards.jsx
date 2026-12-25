import React from "react";
import {
  CheckCircle2,
  Clock,
  IndianRupee,
  MessageSquare,
  ShieldBan,
  TrendingUp,
} from "lucide-react";
import { formatINR } from "../api";

export default function KpiCards({ metrics }) {
  const loaded = Boolean(metrics);

  const cards = [
    {
      label: "Contacted",
      value: loaded ? metrics.contacted : "—",
      sub: loaded ? `${metrics.awaiting_confirmation_count} awaiting confirm` : "Loading…",
      icon: MessageSquare,
      accent: "text-indigo-600 bg-indigo-50",
    },
    {
      label: "Resolved",
      value: loaded ? metrics.resolved : "—",
      sub: loaded
        ? `${metrics.rto_count} RTO · ${metrics.human_takeover_count} takeover`
        : "Loading…",
      icon: CheckCircle2,
      accent: "text-sky-600 bg-sky-50",
    },
    {
      label: "Rescued %",
      value: loaded ? `${metrics.rescued_pct}%` : "—",
      sub: loaded ? `${metrics.rescued} shipments saved` : "Loading…",
      icon: TrendingUp,
      accent: "text-emerald-600 bg-emerald-50",
    },
    {
      label: "Avg Time to Resolve",
      value: loaded ? `${metrics.avg_time_to_resolve_minutes}m` : "—",
      sub: loaded ? `Median ${metrics.median_time_to_resolve_minutes}m (<120m goal)` : "Loading…",
      icon: Clock,
      accent: "text-amber-600 bg-amber-50",
    },
    {
      label: "Est. ₹ Saved",
      value: loaded ? formatINR(metrics.estimated_savings_inr) : "—",
      sub: loaded
        ? `₹${metrics.rto_cost_inr}/RTO · ${formatINR(metrics.avg_cost_per_rescued_inr)}/save`
        : "Loading…",
      icon: IndianRupee,
      accent: "text-teal-600 bg-teal-50",
    },
    {
      label: "Opt-Outs (STOP)",
      value: loaded ? metrics.opted_out_count : "—",
      sub: "Hard legal halt active",
      icon: ShieldBan,
      accent: "text-slate-700 bg-slate-100",
    },
  ];

  return (
    <section
      aria-label="Ops Console KPI Metrics"
      className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6"
    >
      {cards.map((c) => {
        const Icon = c.icon;
        return (
          <div
            key={c.label}
            className="flex items-center gap-2.5 rounded-xl border border-slate-200 bg-white px-3 py-2.5 shadow-sm"
          >
            <span className={`shrink-0 rounded-lg p-2 ${c.accent}`}>
              <Icon className="h-4 w-4" />
            </span>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[11px] font-medium text-slate-500">{c.label}</div>
              <div className="text-lg font-bold leading-tight tracking-tight text-slate-900">
                {c.value}
              </div>
              <div className="truncate text-[10px] text-slate-400">{c.sub}</div>
            </div>
          </div>
        );
      })}
    </section>
  );
}
