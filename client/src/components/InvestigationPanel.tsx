import { useEffect, useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api";
import { formatPeriod, formatValue } from "../format";
import type { AnalysisOptions, AnalysisReport, AnomalyPoint, Filter, User } from "../types";

export function InvestigationPanel({ user, filters }: { user: User; filters: Filter[] }) {
  const [options, setOptions] = useState<AnalysisOptions | null>(null);
  const [metric, setMetric] = useState("net_revenue");
  const [dimension, setDimension] = useState(user.id === "meera" ? "city" : "segment");
  const [range, setRange] = useState("last_6_months");
  const [compare, setCompare] = useState<"previous_period" | "previous_year">("previous_period");
  const [useFilters, setUseFilters] = useState(true);
  const [report, setReport] = useState<AnalysisReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api.analysisOptions(user.id).then((value) => { if (active) setOptions(value); })
      .catch((e: Error) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [user.id]);

  const selected = options?.metrics.find((m) => m.name === metric);
  const run = async () => {
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      setReport(await api.analyze(user.id, {
        metric, dimension, time_range: { preset: range }, compare,
        filters: useFilters ? filters : [],
      }));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  };
  const download = () => {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `investigation-${report.user}-${report.metric.name}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const fmt = (value: number | null) => formatValue(value, report?.metric.format);
  const changed = () => setReport(null);

  return <section className="investigation" aria-label="Metric investigation">
    <div className="investigation-intro">
      <div><span className="eyebrow">Evidence-backed analytics</span>
        <h2>What changed, and where?</h2>
        <p>Compare periods, identify contributors, and inspect unusual months. Every result respects {user.name.split(" ")[0]}&apos;s access.</p>
      </div>
      <span className="pill access">Access: {user.access}</span>
    </div>
    <form className="card investigation-form" onSubmit={(e) => { e.preventDefault(); void run(); }}>
      <fieldset disabled={busy || !options}>
        <label>Metric<select value={metric} onChange={(e) => {
          setMetric(e.target.value);
          const next = options?.metrics.find((m) => m.name === e.target.value);
          if (next && !next.dimensions.includes(dimension)) setDimension(next.dimensions[0] ?? "channel");
          changed();
        }}>{options?.metrics.map((m) => <option key={m.name} value={m.name}>{m.label}</option>)}</select></label>
        <label>Break down by<select value={dimension} onChange={(e) => { setDimension(e.target.value); changed(); }}>
          {options?.dimensions.filter((d) => selected?.dimensions.includes(d.name)).map((d) =>
            <option key={d.name} value={d.name}>{d.label}</option>)}
        </select></label>
        <label>Current period<select value={range} onChange={(e) => { setRange(e.target.value); changed(); }}>
          <option value="last_30_days">Last 30 days</option><option value="last_90_days">Last 90 days</option>
          <option value="last_6_months">Last 6 months</option><option value="last_12_months">Last 12 months</option>
        </select></label>
        <label>Compare with<select value={compare} onChange={(e) => { setCompare(e.target.value as typeof compare); changed(); }}>
          <option value="previous_period">Previous period</option><option value="previous_year">Previous year</option>
        </select></label>
        <button className="primary" type="submit">{busy ? "Investigating…" : "Investigate change"}</button>
      </fieldset>
      {filters.length > 0 && <label className="filter-toggle"><input type="checkbox" checked={useFilters} disabled={busy}
        onChange={(e) => { setUseFilters(e.target.checked); changed(); }} />
        Use dashboard filters: {filters.map((f) => `${f.dimension} ${f.op === "not_in" ? "excluding " : ""}${f.values.join(", ")}`).join("; ")}
      </label>}
      <p className="muted small">Additive metrics only, so contributions can be checked against the total. Dates are relative to the warehouse&apos;s latest day.</p>
    </form>
    {error && <p role="alert" className="error banner">{error}</p>}
    {!report && !busy && !error && <div className="investigation-empty card">
      <h3>Turn a dashboard into an investigation</h3>
      <p>Try net revenue by customer segment over the last six months. You will get a period comparison, ranked contributions, unusual-month signals, and the queries behind each result.</p>
      <div className="feature-pills"><span>Period comparison</span><span>Contribution analysis</span><span>Explainable signals</span></div>
    </div>}
    {busy && <p role="status" className="muted">Running three governed queries and checking the evidence…</p>}
    {report && <>
      <div className="report-heading"><div><h2>{report.metric.label} investigation</h2>
        <p className="muted small">{report.time_range.start} to {report.time_range.end} vs {report.previous_range.start} to {report.previous_range.end}</p>
      </div><button onClick={download}>Download evidence</button></div>
      <div className="analysis-kpis">
        <div className="card"><span>Previous period</span><strong>{fmt(report.previous)}</strong></div>
        <div className="card"><span>Current period</span><strong>{fmt(report.current)}</strong></div>
        <div className="card"><span>Absolute change</span><strong>{report.delta > 0 ? "+" : ""}{fmt(report.delta)}</strong></div>
        <div className="card"><span>Relative change</span><strong>{report.change_pct === null ? "No baseline" : formatValue(report.change_pct, "percent")}</strong></div>
      </div>
      <div className="analysis-grid">
        <section className="card"><div className="card-head"><h3>Where the change happened</h3>
          <span className={`pill ${report.reconciliation.ok ? "verified" : "access"}`}>{report.reconciliation.ok ? "Totals reconciled" : "Incomplete breakdown"}</span></div>
          <p className="muted small">Ranked by absolute contribution. Blue is an increase; orange is a decrease.</p>
          <div className="contributions">{report.contributions.map((c) => {
            const max = Math.max(...report.contributions.map((item) => Math.abs(item.delta)), 1);
            return <div className="contribution" key={c.value ?? "__null"}>
              <div><strong>{c.value ?? "Unspecified"}</strong><span>{c.delta > 0 ? "+" : ""}{fmt(c.delta)}</span></div>
              <div className="contribution-track"><span className={c.delta >= 0 ? "increase" : "decrease"}
                style={{ width: `${Math.abs(c.delta) / max * 100}%` }} /></div>
              <p>{fmt(c.previous)} → {fmt(c.current)} · {c.share_of_net_change === null ? "No net-change share" : `${formatValue(c.share_of_net_change, "percent")} of net change`}</p>
            </div>;
          })}{report.contributions.length === 0 && <p>No matching activity.</p>}</div>
          <p className="muted small">{report.reconciliation.group_count} groups · unexplained residual {fmt(report.reconciliation.residual)}. Contributions show arithmetic differences, not causes.</p>
        </section>
        <section className="card"><div className="card-head"><h3>Unusual months</h3><span className="pill">{report.anomalies.flagged_count} signals</span></div>
          <ResponsiveContainer width="100%" height={240}>
            <LineChart data={report.anomalies.points} margin={{ top: 12, right: 12, left: 8, bottom: 0 }}>
              <CartesianGrid stroke="#eef0f3" vertical={false} />
              <XAxis dataKey="period" tickFormatter={(v) => formatPeriod(v, "month")} tick={{ fontSize: 11 }} minTickGap={20} />
              <YAxis tickFormatter={(v) => formatValue(v, report.metric.format, true)} width={75} tick={{ fontSize: 11 }} />
              <Tooltip formatter={(v) => formatValue(v, report.metric.format)} labelFormatter={(v) => formatPeriod(v, "month")} />
              <Line dataKey="baseline" name="Trailing median" stroke="#94a3b8" strokeDasharray="5 4" dot={false} isAnimationActive={false} />
              <Line dataKey="value" name={report.metric.label} stroke="#257de0" strokeWidth={2} isAnimationActive={false}
                dot={(props: { cx?: number; cy?: number; payload?: AnomalyPoint }) => <circle key={props.payload?.period}
                  cx={props.cx} cy={props.cy} r={props.payload?.flagged ? 5 : 2} fill={props.payload?.flagged ? "#d97706" : "#257de0"} />} />
            </LineChart>
          </ResponsiveContainer>
          <p className="muted small">Solid: actual · dashed: trailing median · orange dots: unusual months.</p>
          <div className="signal-list">{report.anomalies.points.filter((p) => p.flagged).map((p) =>
            <div className="signal" key={p.period}><strong>{formatPeriod(p.period, "month")} · {p.direction}</strong>
              <span>{fmt(p.value)} vs baseline {fmt(p.baseline)}</span>
              <small>Expected band {fmt(p.lower)} to {fmt(p.upper)} · {p.history_months} prior months</small></div>)}
            {report.anomalies.flagged_count === 0 && <p>{report.anomalies.scored_count ? "No unusual months under this rule." : "Not enough complete monthly history to score anomalies."}</p>}
          </div>
          <details><summary>How signals are calculated</summary><p className="small">{report.anomalies.method}</p>
            <p className="muted small">{report.anomalies.scored_count} months scored. {report.anomalies.limitation}</p></details>
        </section>
      </div>
      <section className="card evidence"><h3>Evidence & reproducibility</h3>
        <p className="muted small">Generated for {user.name} · access: {report.access}. Download includes inputs, results, thresholds, and supporting queries.</p>
        {report.notes.map((note) => <p className="small muted" key={note}>{note}</p>)}
        {report.evidence.map((e) => <details key={e.name}><summary>{e.name} · {e.row_count} rows · {e.ms} ms</summary>
          <h4>Semantic query</h4><pre>{JSON.stringify(e.query, null, 2)}</pre>
          <h4>Compiled SQL</h4><pre>{e.sql}</pre>
          {e.notes.map((note) => <p className="small muted" key={note}>{note}</p>)}</details>)}
      </section>
    </>}
  </section>;
}
