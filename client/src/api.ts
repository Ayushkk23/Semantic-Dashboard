import type { AgentReply, AnalysisOptions, AnalysisReport, AnalysisRequest, DashboardEdit, DashboardView, EditPreview, Health, User } from "./types";

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8010";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body.detail;
    throw new Error(typeof detail === "string" ? detail : Array.isArray(detail)
      ? detail.map((item: { msg?: string }) => item.msg ?? "Invalid input").join("; ")
      : `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => call<Health>("/api/health"),
  switchProvider: (provider: "fake" | "gemini") => call<Health>("/api/provider", {
    method: "POST", body: JSON.stringify({ provider }),
  }),
  users: () => call<User[]>("/api/users"),
  dashboard: (user: string) => call<DashboardView>(`/api/users/${user}/dashboard`),
  suggestions: (user: string) => call<string[]>(`/api/users/${user}/suggestions`),
  chat: (user: string, message: string) =>
    call<{ reply: AgentReply; view: DashboardView }>(`/api/users/${user}/chat`, {
      method: "POST",
      body: JSON.stringify({ message }),
    }),
  undo: (user: string) => call<DashboardView>(`/api/users/${user}/undo`, { method: "POST" }),
  reset: (user: string) => call<DashboardView>(`/api/users/${user}/reset`, { method: "POST" }),
  analysisOptions: (user: string) => call<AnalysisOptions>(`/api/users/${user}/analysis-options`),
  dimensionValues: (user: string, dimension: string) =>
    call<string[]>(`/api/users/${user}/dimensions/${encodeURIComponent(dimension)}/values`),
  analyze: (user: string, body: AnalysisRequest) => call<AnalysisReport>(`/api/users/${user}/analysis`, {
    method: "POST", body: JSON.stringify(body),
  }),
  preview: (user: string, body: DashboardEdit) => call<EditPreview>(`/api/users/${user}/dashboard/preview`, {
    method: "POST", body: JSON.stringify(body),
  }),
  edit: (user: string, body: DashboardEdit) => call<DashboardView>(`/api/users/${user}/dashboard`, {
    method: "PATCH", body: JSON.stringify(body),
  }),
};
