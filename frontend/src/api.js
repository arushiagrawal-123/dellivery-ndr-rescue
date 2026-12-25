const API_BASE = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      detail = data.detail || detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  getHealth: () => request("/api/health"),
  getMetrics: () => request("/api/metrics"),
  listConversations: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v && v !== "all") qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request(`/api/conversations${suffix}`);
  },
  getConversation: (id) => request(`/api/conversations/${id}`),
  sendCustomerMessage: (id, text) =>
    request(`/api/conversations/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  toggleTakeover: (id, enabled) =>
    request(`/api/conversations/${id}/takeover`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),
  sendOpsMessage: (id, text) =>
    request(`/api/conversations/${id}/ops-message`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  sendReminder: (id) =>
    request(`/api/conversations/${id}/reminder`, { method: "POST" }),
  escalateVoice: (id) =>
    request(`/api/conversations/${id}/voice-escalate`, { method: "POST" }),
  createSandboxNdr: (payload) =>
    request("/api/sandbox/ndr", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  syncTms: (payload) =>
    request("/api/tms/sync", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listBrands: () => request("/api/brands"),
  updateBrand: (brandName, payload) =>
    request(`/api/brands/${encodeURIComponent(brandName)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
};

export function formatINR(value) {
  const num = Number(value || 0);
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: num < 10 ? 2 : 0,
  }).format(num);
}

export function formatReason(code) {
  const map = {
    CUSTOMER_NOT_REACHABLE: "Not Reachable",
    ADDRESS_ISSUE: "Address Issue",
    FUTURE_DELIVERY_REQUESTED: "Future Delivery",
    COD_NOT_READY: "COD Not Ready",
    CUSTOMER_REFUSED: "Refused / RTO",
  };
  return map[code] || code;
}

export function formatLang(lang) {
  const map = { en: "EN", hinglish: "Hinglish", hi: "हिन्दी", ta: "தமிழ்" };
  return map[lang] || lang;
}

export function parseUtcDate(iso) {
  if (!iso) return null;
  if (iso instanceof Date) return iso;
  const s = String(iso).trim();
  // SQLite / naive ISO timestamps represent UTC without a trailing Z or offset
  const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(s);
  const normalized = hasTz ? s : `${s.replace(" ", "T")}Z`;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatISTTime(iso) {
  const d = parseUtcDate(iso);
  if (!d) return "";
  const formatted = d.toLocaleTimeString("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
  return `${formatted.toLowerCase()} IST`;
}

export function formatISTDateTime(iso) {
  const d = parseUtcDate(iso);
  if (!d) return "";
  const datePart = d.toLocaleDateString("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "2-digit",
    month: "short",
  });
  const timePart = formatISTTime(d);
  return `${datePart}, ${timePart}`;
}

export const BLOCKED_OUTREACH_STATUSES = [
  "escalated",
  "opted_out",
  "resolved",
  "closed",
  "rto",
  "closed_politely",
];

export const STATUS_STYLES = {
  open: "bg-sky-50 text-sky-700 border-sky-200",
  awaiting_confirmation: "bg-amber-50 text-amber-700 border-amber-200",
  resolved: "bg-emerald-50 text-emerald-700 border-emerald-200",
  rto: "bg-rose-50 text-rose-700 border-rose-200",
  opted_out: "bg-slate-900 text-white border-slate-900",
  escalated: "bg-violet-50 text-violet-700 border-violet-200",
  closed_politely: "bg-slate-100 text-slate-700 border-slate-300",
};
