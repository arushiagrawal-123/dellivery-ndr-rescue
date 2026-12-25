import React, { useEffect, useRef, useState } from "react";
import { CheckCheck, Plus, Send, ShieldBan, Sparkles } from "lucide-react";
import { api, formatISTTime, formatLang, formatReason } from "../api";

const QUICK_REPLIES = {
  en: [
    "Deliver tomorrow in the evening please",
    "The address is wrong. Flat 302, Shanti Apartments, near SBI ATM, pincode 560038",
    "Cash not ready. Can I pay online?",
    "Discount do toh le lunga",
    "Yes, correct",
    "STOP",
  ],
  hinglish: [
    "Main ghar pe nahi tha, parso subah theek hai",
    "Address galat hai. House 14, Kamaraj Nagar, Hanuman temple ke paas, pin 411021",
    "Discount do toh le lunga",
    "Haan sahi hai",
    "STOP",
  ],
  hi: [
    "हाँ चाहिए, परसों शाम में आ जाइए।",
    "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?",
    "छूट दो तो ले लूँगा।",
    "हाँ, सही है",
    "STOP",
  ],
  ta: [
    "ஆம் வேண்டும். நாளை மாலை வாருங்கள்.",
    "பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?",
    "தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.",
    "ஆம், சரி",
    "STOP",
  ],
};

export default function SandboxChat({ conversations, onConversationUpdated }) {
  const [activeConv, setActiveConv] = useState(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const [form, setForm] = useState({
    reason_code: "CUSTOMER_NOT_REACHABLE",
    language: "hinglish",
    customer_name: "Rohan Sharma",
    brand: "boAt",
    city: "Mumbai",
    pincode: "400013",
    cod_amount: 899,
    use_remote_tms: true,
  });

  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeConv?.messages?.length]);

  const selectExisting = async (id) => {
    setError("");
    try {
      const detail = await api.getConversation(id);
      setActiveConv(detail);
    } catch (err) {
      setError(err.message);
    }
  };

  const handleCreateSandbox = async (e) => {
    e.preventDefault();
    setCreating(true);
    setError("");
    try {
      const detail = await api.createSandboxNdr({
        ...form,
        cod_amount: Number(form.cod_amount || 799),
      });
      setActiveConv(detail);
      onConversationUpdated?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const sendMessage = async (textToSend) => {
    const text = (textToSend ?? draft).trim();
    if (!text || !activeConv) return;
    setSending(true);
    setError("");
    setDraft("");
    try {
      const updated = await api.sendCustomerMessage(activeConv.id, text);
      setActiveConv(updated);
      onConversationUpdated?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  };

  const chips = QUICK_REPLIES[activeConv?.language || form.language] || QUICK_REPLIES.en;

  return (
    <div className="grid h-[calc(100vh-148px)] min-h-[600px] grid-cols-1 gap-4 lg:grid-cols-12">
      {/* Left column: Create Sandbox NDR + Recent Chats */}
      <div className="flex flex-col gap-3 lg:col-span-4">
        <form
          onSubmit={handleCreateSandbox}
          className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
        >
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
              <Sparkles className="h-4 w-4 text-wa-teal" />
              New Sandbox NDR Chat
            </h3>
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
              POST /v1/sandbox/ndr
            </span>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2.5 text-xs">
            <label className="col-span-2 block">
              <span className="mb-1 block text-[11px] font-medium text-slate-600">
                NDR Failure Reason
              </span>
              <select
                value={form.reason_code}
                onChange={(e) => setForm({ ...form, reason_code: e.target.value })}
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 focus:border-wa-teal focus:bg-white focus:outline-none"
              >
                <option value="CUSTOMER_NOT_REACHABLE">Customer Not Reachable</option>
                <option value="ADDRESS_ISSUE">Address Issue</option>
                <option value="FUTURE_DELIVERY_REQUESTED">Future Delivery Requested</option>
                <option value="COD_NOT_READY">COD Not Ready</option>
                <option value="CUSTOMER_REFUSED">Customer Refused</option>
              </select>
            </label>

            <label className="block">
              <span className="mb-1 block text-[11px] font-medium text-slate-600">Language</span>
              <select
                value={form.language}
                onChange={(e) => setForm({ ...form, language: e.target.value })}
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 focus:border-wa-teal focus:bg-white focus:outline-none"
              >
                <option value="en">English</option>
                <option value="hinglish">Hinglish</option>
                <option value="hi">Hindi (हिन्दी)</option>
                <option value="ta">Tamil (தமிழ்)</option>
              </select>
            </label>

            <label className="block">
              <span className="mb-1 block text-[11px] font-medium text-slate-600">Brand</span>
              <select
                value={form.brand}
                onChange={(e) => setForm({ ...form, brand: e.target.value })}
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 focus:border-wa-teal focus:bg-white focus:outline-none"
              >
                {[
                  "boAt",
                  "Bewakoof",
                  "Mamaearth",
                  "Plum",
                  "Snitch",
                  "Wakefit",
                  "Sugar Cosmetics",
                  "Lenskart Lite",
                  "Bombay Shaving Co",
                  "The Souled Store",
                ].map((b) => (
                  <option key={b} value={b}>
                    {b}
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="mb-1 block text-[11px] font-medium text-slate-600">
                Customer Name
              </span>
              <input
                type="text"
                value={form.customer_name}
                onChange={(e) => setForm({ ...form, customer_name: e.target.value })}
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 focus:border-wa-teal focus:bg-white focus:outline-none"
              />
            </label>

            <label className="block">
              <span className="mb-1 block text-[11px] font-medium text-slate-600">COD (₹)</span>
              <input
                type="number"
                value={form.cod_amount}
                onChange={(e) => setForm({ ...form, cod_amount: e.target.value })}
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 focus:border-wa-teal focus:bg-white focus:outline-none"
              />
            </label>
          </div>

          <button
            type="submit"
            disabled={creating}
            className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-lg bg-wa-header px-3 py-2 text-xs font-semibold text-white transition hover:bg-wa-teal disabled:opacity-60"
          >
            <Plus className="h-3.5 w-3.5" />
            {creating ? "Creating Sandbox NDR…" : "Create & Start Live Chat"}
          </button>
        </form>

        {/* Pick existing conversation */}
        <div className="flex flex-1 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="border-b border-slate-100 px-3.5 py-2 text-xs font-semibold text-slate-700">
            Or Pick an Existing Shipment
          </div>
          <div className="flex-1 divide-y divide-slate-100 overflow-y-auto">
            {conversations.slice(0, 18).map((c) => (
              <button
                key={c.id}
                onClick={() => selectExisting(c.id)}
                className={`w-full px-3.5 py-2 text-left text-xs transition ${
                  activeConv?.id === c.id ? "bg-emerald-50" : "hover:bg-slate-50"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono font-semibold text-slate-800">{c.awb}</span>
                  <span className="text-[10px] font-medium text-wa-teal">
                    {formatLang(c.language)}
                  </span>
                </div>
                <div className="text-[11px] text-slate-500">
                  {c.customer_name} · {formatReason(c.reason_code)}
                </div>
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Right column: Realistic WhatsApp Chat Window */}
      <div className="flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-8">
        {/* WA Header */}
        <div className="flex items-center justify-between bg-wa-header px-4 py-3 text-white">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-wa-teal font-bold">
              D
            </div>
            <div>
              <div className="text-sm font-semibold">
                {activeConv ? `${activeConv.shipment.brand} via Dellivery` : "Dellivery NDR Assistant"}
              </div>
              <div className="text-[11px] text-emerald-100">
                {activeConv
                  ? `${activeConv.shipment.awb} · ${formatLang(activeConv.language)} · ${activeConv.status.replace(/_/g, " ")}`
                  : "Create a sandbox NDR or select a chat to start messaging"}
              </div>
            </div>
          </div>
          {activeConv?.opted_out && (
            <span className="inline-flex items-center gap-1 rounded-full bg-black/30 px-2.5 py-1 text-[10px] font-semibold">
              <ShieldBan className="h-3 w-3" /> OPTED OUT
            </span>
          )}
        </div>

        {/* Messages Wallpaper */}
        <div className="wa-wallpaper flex-1 space-y-2.5 overflow-y-auto p-4">
          {!activeConv ? (
            <div className="mx-auto mt-16 max-w-sm rounded-xl bg-white/90 p-5 text-center shadow-sm">
              <p className="text-sm font-semibold text-slate-800">Test the Multilingual AI Live</p>
              <p className="mt-1 text-xs text-slate-500">
                Chat as the customer in English, Hinglish, हिन्दी, or தமிழ். Try asking for a
                discount, sending a 5-digit pincode, requesting Sunday delivery, or typing STOP.
              </p>
            </div>
          ) : (
            activeConv.messages.map((m) => {
              const isCustomer = m.role === "customer";
              return (
                <div
                  key={m.id}
                  className={`flex ${isCustomer ? "justify-end" : "justify-start"}`}
                >
                  <div
                    className={`max-w-[78%] rounded-xl px-3.5 py-2 text-[13px] leading-relaxed shadow-sm ${
                      isCustomer
                        ? "rounded-tr-none bg-wa-outgoing text-slate-900"
                        : "rounded-tl-none bg-white text-slate-900"
                    }`}
                  >
                    <div className="whitespace-pre-wrap">{m.text}</div>
                    <div className="mt-1 flex items-center justify-end gap-1 text-[10px] text-slate-500">
                      {m.guardrail_triggered && (
                        <span className="mr-1 rounded bg-rose-100 px-1 text-[9px] font-bold text-rose-700">
                          SAFE GUARDRAIL
                        </span>
                      )}
                      <span>{formatISTTime(m.created_at)}</span>
                      {isCustomer && <CheckCheck className="h-3.5 w-3.5 text-sky-500" />}
                    </div>
                  </div>
                </div>
              );
            })
          )}
          <div ref={endRef} />
        </div>

        {/* Inline Error */}
        {error && (
          <div className="bg-rose-50 px-4 py-1.5 text-xs text-rose-700">{error}</div>
        )}

        {/* Quick Reply Test Chips */}
        {activeConv && !activeConv.opted_out && (
          <div className="flex gap-1.5 overflow-x-auto border-t border-slate-200 bg-slate-50 px-3 py-2">
            {chips.map((chip) => (
              <button
                key={chip}
                type="button"
                disabled={sending}
                onClick={() => sendMessage(chip)}
                className="shrink-0 rounded-full border border-emerald-200 bg-white px-2.5 py-1 text-[11px] font-medium text-emerald-800 transition hover:bg-emerald-50 disabled:opacity-50"
              >
                {chip}
              </button>
            ))}
          </div>
        )}

        {/* Chat Input */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            sendMessage();
          }}
          className="flex items-center gap-2 border-t border-slate-200 bg-[#f0f2f5] p-3"
        >
          <input
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            disabled={!activeConv || sending || activeConv?.opted_out}
            placeholder={
              activeConv?.opted_out
                ? "You have opted out — send disabled"
                : "Type a message as the customer..."
            }
            className="flex-1 rounded-full border border-slate-200 bg-white px-4 py-2.5 text-sm text-slate-800 focus:border-wa-teal focus:outline-none disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={!draft.trim() || !activeConv || sending || activeConv?.opted_out}
            className="flex h-10 w-10 items-center justify-center rounded-full bg-wa-teal text-white shadow-sm transition hover:bg-wa-header disabled:opacity-45"
          >
            <Send className="h-4 w-4" />
          </button>
        </form>
      </div>
    </div>
  );
}
