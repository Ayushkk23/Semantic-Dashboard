import { useEffect, useState } from "react";
import { api } from "../api";
import { formatValue } from "../format";
import type { ControlOp, DashboardEdit, DashboardView, EditPreview, User } from "../types";

export function DashboardControls({ user, view, busy, onApply }: {
  user: User; view: DashboardView; busy: boolean;
  onApply: (edit: DashboardEdit) => Promise<void>;
}) {
  const [range, setRange] = useState("");
  const [grain, setGrain] = useState("");
  const [dimension, setDimension] = useState("state");
  const [value, setValue] = useState("");
  const [values, setValues] = useState<string[]>([]);
  const [valuesLoading, setValuesLoading] = useState(true);
  const [filterAction, setFilterAction] = useState("keep");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ edit: DashboardEdit; result: EditPreview } | null>(null);
  const dashboard = view.dashboard!;
  const activePreview = preview?.edit.expected_dashboard === dashboard ? preview : null;
  const disabled = busy || pending;

  useEffect(() => {
    let active = true;
    setValuesLoading(true);
    setValues([]);
    setValue("");
    api.dimensionValues(user.id, dimension).then((items) => {
      if (active) { setValues(items); setValuesLoading(false); }
    }).catch((e: Error) => { if (active) { setError(e.message); setValuesLoading(false); } });
    return () => { active = false; };
  }, [user.id, dimension]);

  const invalidate = () => { setPreview(null); setError(null); };
  const getPreview = async () => {
    const ops: ControlOp[] = [];
    if (range) ops.push({ op: "set_time_range", time_range: { preset: range } });
    if (grain) ops.push({ op: "set_grain", grain });
    if (filterAction === "set" && value) ops.push({ op: "set_filter", filter: { dimension, op: "in", values: [value] } });
    if (filterAction === "remove") ops.push({ op: "remove_filter", dimension });
    if (!ops.length) { setError("Choose a date range, time grain, or filter change first."); return; }
    const edit = { ops, expected_dashboard: dashboard };
    setPending(true);
    setError(null);
    setPreview(null);
    try { setPreview({ edit, result: await api.preview(user.id, edit) }); }
    catch (e) { setError((e as Error).message); }
    finally { setPending(false); }
  };
  const apply = async () => {
    if (!activePreview) return;
    setPending(true);
    try {
      await onApply(activePreview.edit);
      setPreview(null); setRange(""); setGrain(""); setFilterAction("keep"); setValue("");
    } catch (e) { setError((e as Error).message); setPreview(null); }
    finally { setPending(false); }
  };
  const canFilter = filterAction !== "set" || (!valuesLoading && Boolean(value));
  return <details className="card dashboard-controls">
    <summary>Explore with controls <span className="muted small">Preview changes before saving</span></summary>
    <p className="muted small">Date changes apply to every widget, including widget-specific ranges. Access remains locked to {user.access}.</p>
    <form onSubmit={(e) => { e.preventDefault(); void getPreview(); }}>
      <fieldset disabled={disabled} onChange={invalidate}>
        <label>Date range<select value={range} onChange={(e) => setRange(e.target.value)}>
          <option value="">Keep existing ranges</option>
          <option value="last_30_days">Last 30 days</option><option value="last_90_days">Last 90 days</option>
          <option value="last_6_months">Last 6 months</option><option value="last_12_months">Last 12 months</option>
          <option value="all_time">All time</option>
        </select></label>
        <label>Time charts<select value={grain} onChange={(e) => setGrain(e.target.value)}>
          <option value="">Keep existing grain</option><option value="day">Daily</option>
          <option value="week">Weekly</option><option value="month">Monthly</option><option value="quarter">Quarterly</option>
        </select></label>
        <label>Filter action<select value={filterAction} onChange={(e) => setFilterAction(e.target.value)}>
          <option value="keep">Keep filters</option><option value="set">Set filter</option><option value="remove">Remove filter</option>
        </select></label>
        {filterAction !== "keep" && <label>Dimension<select value={dimension} onChange={(e) => { setDimension(e.target.value); setValue(""); }}>
          {["state", "region", "city", "segment", "channel", "category"].map((d) => <option key={d} value={d}>{d}</option>)}
        </select></label>}
        {filterAction === "set" && <label>Allowed value<select value={value} disabled={valuesLoading} onChange={(e) => setValue(e.target.value)}>
          <option value="">{valuesLoading ? "Loading…" : "Choose a value"}</option>
          {values.map((v) => <option key={v} value={v}>{v}</option>)}
        </select></label>}
        <button type="submit" disabled={!canFilter}>{pending ? "Working…" : "Preview changes"}</button>
      </fieldset>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {activePreview && <div className="edit-preview" aria-live="polite">
      <h3>Preview — dashboard has not been saved</h3>
      <ul>{activePreview.result.changes.map((c) => <li key={c}>{c}</li>)}</ul>
      {activePreview.result.warnings.map((warning) => <p className="warn" key={warning}>{warning}</p>)}
      <div className="table-wrap"><table><thead><tr><th>Widget</th><th>Before</th><th>After</th></tr></thead><tbody>
        {activePreview.result.widgets.map((item) => {
          const before = view.widgets.find((w) => w.widget.id === item.widget.id);
          const metric = item.widget.query.metrics[0]!;
          const format = view.formats[metric]?.format;
          const scalar = item.widget.type === "kpi";
          return <tr key={item.widget.id}><td>{item.widget.title}</td>
            <td>{scalar ? formatValue(before?.data?.rows[0]?.[metric], format) : `${before?.data?.row_count ?? 0} rows · ${before?.query.grain ?? "totals"}`}</td>
            <td>{item.error ?? (scalar ? formatValue(item.data?.rows[0]?.[metric], format) : `${item.data?.row_count ?? 0} rows · ${item.query.grain ?? "totals"}`)}</td></tr>;
        })}
      </tbody></table></div>
      <div className="preview-actions"><button type="button" className="primary" disabled={disabled || activePreview.result.widgets.some((w) => w.error)} onClick={() => void apply()}>Apply to dashboard</button>
        <button type="button" disabled={disabled} onClick={() => setPreview(null)}>Discard preview</button>
        <span className="muted small">Saved edits appear in history and can be undone.</span></div>
    </div>}
  </details>;
}
