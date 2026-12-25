import React, { useCallback, useEffect, useState } from "react";
import {
  LayoutDashboard,
  MessageCircle,
  PackageCheck,
  RefreshCw,
  SlidersHorizontal,
} from "lucide-react";
import { api } from "./api";
import BrandConfigPanel from "./components/BrandConfigPanel";
import EventTimeline from "./components/EventTimeline";
import KpiCards from "./components/KpiCards";
import SandboxChat from "./components/SandboxChat";
import ShipmentList from "./components/ShipmentList";
import TranscriptPanel from "./components/TranscriptPanel";

export default function App() {
  const [tab, setTab] = useState("ops"); // ops | chat | brands
  const [metrics, setMetrics] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [selectedDetail, setSelectedDetail] = useState(null);
  const [loadingList, setLoadingList] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [toast, setToast] = useState(null);
  const [filters, setFilters] = useState({
    status: "all",
    reason: "all",
    language: "all",
    q: "",
  });

  const notify = (msg, type = "info") => {
    setToast({ msg, type });
    setTimeout(() => setToast(null), 3200);
  };

  const loadData = useCallback(async () => {
    setLoadingList(true);
    try {
      const [m, list] = await Promise.all([
        api.getMetrics(),
        api.listConversations(filters),
      ]);
      setMetrics(m);
      setConversations(list);
      if (list.length > 0 && !list.some((c) => c.id === selectedId)) {
        setSelectedId(list[0].id);
      }
    } catch (err) {
      notify(err.message, "error");
    } finally {
      setLoadingList(false);
    }
  }, [filters, selectedId]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (!selectedId) {
      setSelectedDetail(null);
      return;
    }
    api
      .getConversation(selectedId)
      .then(setSelectedDetail)
      .catch((err) => notify(err.message, "error"));
  }, [selectedId]);

  const refreshSelected = async (id) => {
    const [m, list, detail] = await Promise.all([
      api.getMetrics(),
      api.listConversations(filters),
      api.getConversation(id),
    ]);
    setMetrics(m);
    setConversations(list);
    setSelectedDetail(detail);
  };

  const handleToggleTakeover = async (id, enabled) => {
    setActionBusy(true);
    try {
      await api.toggleTakeover(id, enabled);
      await refreshSelected(id);
      notify(enabled ? "Human takeover enabled — AI paused." : "AI resumed for this chat.");
    } catch (err) {
      notify(err.message, "error");
    } finally {
      setActionBusy(false);
    }
  };

  const handleSendOpsMessage = async (id, text) => {
    setActionBusy(true);
    try {
      await api.sendOpsMessage(id, text);
      await refreshSelected(id);
      notify("Sent reply as Ops Desk.");
    } catch (err) {
      notify(err.message, "error");
    } finally {
      setActionBusy(false);
    }
  };

  const handleSendReminder = async (id) => {
    setActionBusy(true);
    try {
      await api.sendReminder(id);
      await refreshSelected(id);
      notify("Sent the single polite reminder.");
    } catch (err) {
      notify(err.message, "error");
    } finally {
      setActionBusy(false);
    }
  };

  const handleVoiceEscalate = async (id) => {
    setActionBusy(true);
    try {
      const res = await api.escalateVoice(id);
      await refreshSelected(id);
      notify(`Voice call ${res.provider} queued (${res.call_sid}).`);
    } catch (err) {
      notify(err.message, "error");
    } finally {
      setActionBusy(false);
    }
  };

  const navItems = [
    { id: "ops", label: "Ops Console", icon: LayoutDashboard },
    { id: "chat", label: "WhatsApp Sandbox", icon: MessageCircle },
    { id: "brands", label: "Brand Config", icon: SlidersHorizontal },
  ];

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Top Navbar */}
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1600px] items-center justify-between gap-4 px-4 py-2.5 sm:px-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-600 to-teal-500 text-white shadow-sm">
              <PackageCheck className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-tight text-slate-900">
                Dellivery NDR Rescue
              </h1>
              <p className="text-[11px] text-slate-500">
                Gurugram Ops Desk · Multilingual AI Pilot
              </p>
            </div>
          </div>

          <nav className="flex items-center gap-1 rounded-xl bg-slate-100 p-1">
            {navItems.map((n) => {
              const Icon = n.icon;
              const active = tab === n.id;
              return (
                <button
                  key={n.id}
                  onClick={() => setTab(n.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    active
                      ? "bg-white text-slate-900 shadow-sm"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">{n.label}</span>
                </button>
              );
            })}
          </nav>

          <button
            onClick={loadData}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingList ? "animate-spin" : ""}`} />
            <span className="hidden sm:inline">Refresh</span>
          </button>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-[1600px] space-y-4 px-4 py-4 sm:px-6">
        {tab === "ops" && (
          <>
            <KpiCards metrics={metrics} />
            <div className="grid h-[calc(100vh-196px)] min-h-[540px] grid-cols-1 gap-4 lg:grid-cols-[345px_minmax(0,1fr)_300px]">
              <div className="h-full min-w-0 overflow-hidden">
                <ShipmentList
                  conversations={conversations}
                  selectedId={selectedId}
                  onSelect={setSelectedId}
                  filters={filters}
                  onFilterChange={setFilters}
                  loading={loadingList}
                />
              </div>
              <div className="h-full min-w-0 overflow-hidden">
                <TranscriptPanel
                  conversation={selectedDetail}
                  onToggleTakeover={handleToggleTakeover}
                  onSendOpsMessage={handleSendOpsMessage}
                  onSendReminder={handleSendReminder}
                  onVoiceEscalate={handleVoiceEscalate}
                  actionBusy={actionBusy}
                />
              </div>
              <div className="h-full min-w-0 overflow-hidden">
                <EventTimeline conversation={selectedDetail} />
              </div>
            </div>
          </>
        )}

        {tab === "chat" && (
          <SandboxChat
            conversations={conversations}
            onConversationUpdated={loadData}
          />
        )}

        {tab === "brands" && <BrandConfigPanel />}
      </main>

      {/* Toast */}
      {toast && (
        <div
          className={`fixed bottom-4 right-4 z-50 rounded-xl px-4 py-2.5 text-xs font-semibold shadow-lg ${
            toast.type === "error"
              ? "bg-rose-600 text-white"
              : "bg-slate-900 text-white"
          }`}
        >
          {toast.msg}
        </div>
      )}
    </div>
  );
}
