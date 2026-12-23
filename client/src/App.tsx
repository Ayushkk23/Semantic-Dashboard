import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { ChatPanel, type ChatMessage } from "./components/ChatPanel";
import { DashboardControls } from "./components/DashboardControls";
import { InvestigationPanel } from "./components/InvestigationPanel";
import { QueryInspector } from "./components/QueryInspector";
import { WidgetCard } from "./components/WidgetCard";
import { describeRange } from "./format";
import type { DashboardEdit, DashboardView, Health, User } from "./types";

const params = new URLSearchParams(window.location.search);
const initialUser = params.get("user") ?? "tara";
// ?inspect=<widget id> opens that widget's query on load (handy for links and screenshots).
let initialInspect = params.get("inspect");

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [userId, setUserId] = useState(initialUser);
  const userIdRef = useRef(userId);
  userIdRef.current = userId;
  const [view, setView] = useState<DashboardView | null>(null);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [chats, setChats] = useState<Record<string, ChatMessage[]>>({});
  const [inspect, setInspect] = useState<string | null>(null);
  const [busyUsers, setBusyUsers] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"dashboard" | "investigate">("dashboard");
  const [providerBusy, setProviderBusy] = useState(false);

  useEffect(() => {
    Promise.all([api.health(), api.users()])
      .then(([h, u]) => {
        setHealth(h);
        setUsers(u);
      })
      .catch((e: Error) => setError(`Cannot reach the API (${e.message}). Is the server running on port 8010?`));
  }, []);

  const load = useCallback((id: string) => {
    setInspect(null);
    Promise.all([api.dashboard(id), api.suggestions(id)])
      .then(([v, s]) => {
        if (userIdRef.current !== id) return;
        setView(v);
        setSuggestions(s);
        setError(null);
        if (initialInspect) {
          setInspect(initialInspect);
          initialInspect = null;
        }
      })
      .catch((e: Error) => {
        if (userIdRef.current === id) setError(e.message);
      });
  }, []);

  useEffect(() => {
    load(userId);
    const url = new URL(window.location.href);
    url.searchParams.set("user", userId);
    window.history.replaceState(null, "", url);
  }, [userId, load]);

  const addMessage = (target: string, m: ChatMessage) =>
    setChats((c) => ({ ...c, [target]: [...(c[target] ?? []), m] }));

  const busy = Boolean(busyUsers[userId]);

  const send = async (text: string) => {
    const target = userId;
    addMessage(target, { role: "user", text });
    setBusyUsers((b) => ({ ...b, [target]: true }));
    try {
      const { reply, view: next } = await api.chat(target, text);
      addMessage(target, { role: "agent", text: reply.reply, steps: reply.steps });
      if (userIdRef.current === target) setView(next);
    } catch (e) {
      addMessage(target, { role: "agent", text: `Error: ${(e as Error).message}` });
    } finally {
      setBusyUsers((b) => ({ ...b, [target]: false }));
    }
  };

  const act = async (fn: (id: string) => Promise<DashboardView>) => {
    const target = userId;
    setBusyUsers((b) => ({ ...b, [target]: true }));
    try {
      const next = await fn(target);
      if (userIdRef.current === target) {
        setView(next);
        setInspect(null);
      }
    } catch (e) {
      if (userIdRef.current === target) setError((e as Error).message);
    } finally {
      setBusyUsers((b) => ({ ...b, [target]: false }));
    }
  };

  const applyControls = async (edit: DashboardEdit) => {
    const target = userId;
    setBusyUsers((b) => ({ ...b, [target]: true }));
    try {
      const next = await api.edit(target, edit);
      if (userIdRef.current === target) { setView(next); setInspect(null); setError(null); }
    } finally { setBusyUsers((b) => ({ ...b, [target]: false })); }
  };

  const switchProvider = async (provider: "fake" | "gemini") => {
    if (providerBusy || health?.llm === provider) return;
    setProviderBusy(true);
    setError(null);
    try {
      setHealth(await api.switchProvider(provider));
    } catch (e) {
      setError(`Could not switch to ${provider}: ${(e as Error).message}`);
      try { setHealth(await api.health()); } catch { /* keep visible error */ }
    } finally { setProviderBusy(false); }
  };

  const user = users.find((u) => u.id === userId);
  // Never display the previous user's results while the next user's request is in flight.
  const currentView = view?.user === userId ? view : null;
  const dash = currentView?.dashboard;
  const kpis = currentView?.widgets.filter((w) => w.widget.type === "kpi") ?? [];
  const charts = currentView?.widgets.filter((w) => w.widget.type === "line" || w.widget.type === "bar") ?? [];
  const tables = currentView?.widgets.filter((w) => w.widget.type === "table") ?? [];
  const inspected = currentView?.widgets.find((w) => w.widget.id === inspect);
  const card = (w: NonNullable<typeof view>["widgets"][number]) => (
    <WidgetCard
      key={w.widget.id}
      item={w}
      formats={view!.formats}
      selected={w.widget.id === inspect}
      onInspect={() => setInspect(w.widget.id === inspect ? null : w.widget.id)}
    />
  );

  return (
    <div className="page">
      <header className="top">
        <div>
          <h1>Semantic Dashboard Agent</h1>
          <p className="sub">
            Mosaic Market <span className="muted">(a fictional D2C brand)</span> · every employee builds
            their own dashboard, in plain language, on one governed semantic layer
          </p>
        </div>
        {health && (
          <div className="provider-switch" aria-label="LLM provider">
            <button className={health.llm === "fake" ? "active" : ""} disabled={providerBusy}
              onClick={() => void switchProvider("fake")}>Offline</button>
            <button className={health.llm === "gemini" ? "active" : ""} disabled={providerBusy}
              onClick={() => void switchProvider("gemini")}>Gemini</button>
            <span className={`badge ${health.llm}`} title={health.provider_error ?? undefined}>
              {providerBusy ? "Switching…" : health.llm === "fake" ? "Scripted model" : health.model}
            </span>
          </div>
        )}
      </header>

      <nav className="users">
        {users.map((u) => (
          <button
            key={u.id}
            className={`user${u.id === userId ? " active" : ""}`}
            onClick={() => setUserId(u.id)}
          >
            <strong>{u.name}</strong>
            <span>{u.role}</span>
            <em className={u.access === "all rows" ? "" : "restricted"}>sees {u.access}</em>
          </button>
        ))}
      </nav>

      {health?.provider_error && <p className="error banner">Provider error: {health.provider_error}</p>}

      {error && <p className="error banner">{error}</p>}

      <nav className="workspace-tabs" aria-label="Workspace views">
        <button className={tab === "dashboard" ? "active" : ""} aria-pressed={tab === "dashboard"} onClick={() => setTab("dashboard")}>My dashboard</button>
        <button className={tab === "investigate" ? "active" : ""} aria-pressed={tab === "investigate"} onClick={() => setTab("investigate")}>Investigate changes <span>New</span></button>
      </nav>

      {tab === "investigate" ? (user && currentView
        ? <InvestigationPanel key={`${userId}:${JSON.stringify(dash?.filters ?? [])}`} user={user} filters={dash?.filters ?? []} />
        : <p className="muted">Loading user context…</p>) : <div className="layout">
        <main>
          {dash ? (
            <>
              <div className="dash-head">
                <div>
                  <h2 className="dash-title">{dash.title}</h2>
                  <p className="muted">{dash.description}</p>
                  <div className="pills">
                    <span className="pill">{describeRange(dash.time_range)}</span>
                    {dash.filters.map((f) => (
                      <span key={f.dimension} className="pill filter">
                        {f.dimension} {f.op === "not_in" ? "not " : ""}= {f.values.join(", ")}
                      </span>
                    ))}
                    {user && user.access !== "all rows" && (
                      <span className="pill access" title="Row-level access, enforced by the semantic layer">
                        🔒 {user.access}
                      </span>
                    )}
                  </div>
                </div>
                <div className="actions">
                  <button onClick={() => act(api.undo)} disabled={!view?.can_undo || busy}>
                    Undo
                  </button>
                  <button onClick={() => act(api.reset)} disabled={busy} title="Back to the dashboard their first request built">
                    Reset
                  </button>
                </div>
              </div>
              {user && currentView && <DashboardControls key={userId} user={user} view={currentView} busy={busy} onApply={applyControls} />}
              {kpis.length > 0 && <div className="kpis">{kpis.map(card)}</div>}
              {charts.length > 0 && <div className="charts">{charts.map(card)}</div>}
              {tables.map(card)}
              {currentView && currentView.history.length > 0 && <details className="card change-history"><summary>Dashboard change history</summary>
                {[...currentView.history].reverse().slice(0, 10).map((entry, index) => <div key={`${entry.at}-${index}`}>
                  <strong>{entry.request}</strong> <time className="muted small">{new Date(entry.at).toLocaleString()}</time>
                  <p className="small">{entry.changes.join(" ")}</p>
                </div>)}
              </details>}
            </>
          ) : (
            !error && <p className="muted">Loading…</p>
          )}
        </main>
        <aside>
          <ChatPanel
            messages={chats[userId] ?? []}
            suggestions={currentView ? suggestions : []}
            busy={busy || !currentView}
            offline={health?.llm === "fake"}
            onSend={send}
          />
          {inspected ? (
            <QueryInspector item={inspected} onClose={() => setInspect(null)} />
          ) : (
            <p className="muted small hint">
              Press <code>{"</>"} query</code> on any widget to see the semantic query it is bound to and the SQL
              the semantic layer wrote for {user?.name.split(" ")[0] ?? "this user"}.
            </p>
          )}
        </aside>
      </div>}
    </div>
  );
}
