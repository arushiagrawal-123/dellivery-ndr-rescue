import React, { useEffect, useState } from "react";
import { Check, Save, SlidersHorizontal } from "lucide-react";
import { api } from "../api";

const ALL_ACTIONS = ["reattempt", "address_update", "prepaid", "rto"];
const ALL_LANGS = ["en", "hinglish", "hi", "ta"];
const TONES = [
  "warm_helpful",
  "energetic_concise",
  "casual_friendly",
  "warm_reassuring",
  "polite_professional",
  "modern_direct",
  "calm_dependable",
  "courteous_crisp",
];

export default function BrandConfigPanel() {
  const [brands, setBrands] = useState([]);
  const [saving, setSaving] = useState("");
  const [savedBanner, setSavedBanner] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .listBrands()
      .then(setBrands)
      .catch((err) => setError(err.message));
  }, []);

  const updateLocal = (brandName, field, value) => {
    setBrands((prev) =>
      prev.map((b) => (b.brand === brandName ? { ...b, [field]: value } : b))
    );
  };

  const toggleItem = (brandName, field, item) => {
    setBrands((prev) =>
      prev.map((b) => {
        if (b.brand !== brandName) return b;
        const curr = new Set(b[field] || []);
        if (curr.has(item)) curr.delete(item);
        else curr.add(item);
        return { ...b, [field]: Array.from(curr) };
      })
    );
  };

  const saveBrand = async (b) => {
    setSaving(b.brand);
    setError("");
    try {
      await api.updateBrand(b.brand, {
        tone: b.tone,
        allowed_actions: b.allowed_actions,
        languages: b.languages,
        escalation_email: b.escalation_email,
        custom_note: b.custom_note,
      });
      setSavedBanner(b.brand);
      setTimeout(() => setSavedBanner(""), 2200);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving("");
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-bold text-slate-900">
            <SlidersHorizontal className="h-4 w-4 text-indigo-600" />
            Per-Brand Policy &amp; Tone Configuration (G2)
          </h2>
          <p className="text-xs text-slate-500">
            Controls allowed automated actions, tone, and supported languages per D2C brand.
          </p>
        </div>
        {error && <span className="text-xs font-medium text-rose-600">{error}</span>}
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {brands.map((b) => (
          <div
            key={b.brand}
            className="flex flex-col rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">{b.brand}</h3>
              <button
                onClick={() => saveBrand(b)}
                disabled={saving === b.brand}
                className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-50"
              >
                {savedBanner === b.brand ? (
                  <>
                    <Check className="h-3 w-3" /> Saved
                  </>
                ) : (
                  <>
                    <Save className="h-3 w-3" /> {saving === b.brand ? "Saving…" : "Save"}
                  </>
                )}
              </button>
            </div>

            <div className="mt-3 space-y-2.5 text-xs">
              <label className="block">
                <span className="mb-1 block text-[11px] font-medium text-slate-500">Tone</span>
                <select
                  value={b.tone}
                  onChange={(e) => updateLocal(b.brand, "tone", e.target.value)}
                  className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs focus:border-indigo-400 focus:bg-white focus:outline-none"
                >
                  {TONES.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </label>

              <div>
                <span className="mb-1 block text-[11px] font-medium text-slate-500">
                  Allowed Actions
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {ALL_ACTIONS.map((a) => {
                    const active = (b.allowed_actions || []).includes(a);
                    return (
                      <button
                        key={a}
                        type="button"
                        onClick={() => toggleItem(b.brand, "allowed_actions", a)}
                        className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                          active
                            ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                            : "border-slate-200 bg-slate-50 text-slate-400"
                        }`}
                      >
                        {a}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <span className="mb-1 block text-[11px] font-medium text-slate-500">
                  Languages
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {ALL_LANGS.map((l) => {
                    const active = (b.languages || []).includes(l);
                    return (
                      <button
                        key={l}
                        type="button"
                        onClick={() => toggleItem(b.brand, "languages", l)}
                        className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                          active
                            ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                            : "border-slate-200 bg-slate-50 text-slate-400"
                        }`}
                      >
                        {l}
                      </button>
                    );
                  })}
                </div>
              </div>

              <label className="block">
                <span className="mb-1 block text-[11px] font-medium text-slate-500">
                  Escalation Email
                </span>
                <input
                  type="email"
                  value={b.escalation_email || ""}
                  onChange={(e) => updateLocal(b.brand, "escalation_email", e.target.value)}
                  className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs focus:border-indigo-400 focus:bg-white focus:outline-none"
                />
              </label>

              <label className="block">
                <span className="mb-1 block text-[11px] font-medium text-slate-500">
                  Policy Note
                </span>
                <textarea
                  rows={2}
                  value={b.custom_note || ""}
                  onChange={(e) => updateLocal(b.brand, "custom_note", e.target.value)}
                  className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs focus:border-indigo-400 focus:bg-white focus:outline-none"
                />
              </label>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
