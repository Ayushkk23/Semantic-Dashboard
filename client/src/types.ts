// Shapes returned by the FastAPI server (server/app/main.py).

export type Row = Record<string, string | number | null>;

export interface User {
  id: string;
  name: string;
  role: string;
  focus: string;
  access: string;
  first_request: string;
}

export interface Filter {
  dimension: string;
  op: "in" | "not_in";
  values: string[];
}

export interface TimeRange {
  preset?: string | null;
  start?: string | null;
  end?: string | null;
}

export interface SemanticQuery {
  metrics: string[];
  dimensions: string[];
  filters: Filter[];
  grain: string | null;
  time_range: TimeRange | null;
  compare: string | null;
  order_by: { field: string; direction: string }[];
  limit: number | null;
}

export type WidgetType = "kpi" | "line" | "bar" | "table";

export interface Widget {
  id: string;
  type: WidgetType;
  title: string;
  query: SemanticQuery;
  note: string | null;
}

export interface Dashboard {
  title: string;
  description: string;
  filters: Filter[];
  time_range: TimeRange | null;
  widgets: Widget[];
}

export interface QueryResult {
  columns: string[];
  rows: Row[];
  row_count: number;
  time_range: { start: string; end: string };
  previous_range: { start: string; end: string } | null;
  notes: string[];
  sql: string;
  ms: number;
}

export interface RenderedWidget {
  widget: Widget;
  query: SemanticQuery; // the widget's query with dashboard filters and range merged in
  data?: QueryResult;
  error?: string;
}

export type MetricFormat = "inr" | "number" | "percent";

export interface DashboardView {
  user: string;
  dashboard: Dashboard | null;
  widgets: RenderedWidget[];
  formats: Record<string, { label: string; format: MetricFormat }>;
  history: { at: string; request: string; changes: string[] }[];
  updated_at?: string;
  can_undo?: boolean;
}

export interface Step {
  name: string;
  input: Record<string, unknown>;
  ok: boolean;
  summary: string;
}

export interface AgentReply {
  reply: string;
  steps: Step[];
  dashboard_changed: boolean;
  provider: string;
}

export interface Health {
  ok: boolean;
  llm: "fake" | "anthropic" | "gemini";
  model: string;
  provider_error?: string | null;
  data: { start: string; end: string };
}

export interface AnalysisOptions {
  metrics: { name: string; label: string; format: MetricFormat; dimensions: string[] }[];
  dimensions: { name: string; label: string; description: string }[];
  access: string;
}

export interface AnalysisRequest {
  metric: string;
  dimension: string;
  time_range: TimeRange;
  compare: "previous_period" | "previous_year";
  filters: Filter[];
}

export interface AnomalyPoint {
  period: string;
  value: number | null;
  baseline: number | null;
  lower: number | null;
  upper: number | null;
  flagged: boolean;
  direction: "spike" | "dip" | null;
  history_months: number;
  status: string;
}

export interface AnalysisReport {
  user: string;
  access: string;
  generated_at: string;
  request: AnalysisRequest;
  metric: { name: string; label: string; format: MetricFormat };
  dimension: { name: string; label: string };
  current: number;
  previous: number;
  delta: number;
  change_pct: number | null;
  time_range: { start: string; end: string };
  previous_range: { start: string; end: string };
  contributions: {
    value: string | null;
    current: number;
    previous: number;
    delta: number;
    change_pct: number | null;
    share_of_net_change: number | null;
  }[];
  reconciliation: { ok: boolean; group_count: number; residual: number };
  anomalies: {
    points: AnomalyPoint[];
    flagged_count: number;
    scored_count: number;
    method: string;
    limitation: string;
  };
  notes: string[];
  evidence: (QueryResult & { name: string; query: SemanticQuery })[];
}

export type ControlOp =
  | { op: "set_time_range"; time_range: TimeRange }
  | { op: "set_grain"; grain: string }
  | { op: "set_filter"; filter: Filter }
  | { op: "remove_filter"; dimension: string };

export interface DashboardEdit {
  ops: ControlOp[];
  expected_dashboard: Dashboard;
}

export interface EditPreview {
  dashboard: Dashboard;
  changes: string[];
  widgets: RenderedWidget[];
  warnings: string[];
}
