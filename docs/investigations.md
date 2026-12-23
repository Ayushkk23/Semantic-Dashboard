# Evidence-backed investigations

The **Investigate changes** tab adds three capabilities to the governed dashboard:

1. **Period comparison and contribution analysis.** Select an additive metric, a
   dimension, and a period. The service compares with the previous period or year,
   ranks groups by absolute change, and independently checks the grouped totals
   against an ungrouped query. Signed shares can exceed 100% when other groups offset
   the change. A zero previous total produces no percentage, not infinite growth.
2. **Explainable unusual-month detection.** A trailing median/MAD rule scans up to
   twelve months of history ending at the selected period. Every signal includes
   its baseline, threshold band, and number of historical months. Partial and missing
   months are not scored. There is no LLM in these calculations.
3. **Previewable dashboard controls.** Change dates, time grain, and filters through
   direct controls. Preview shows proposed edits, KPI values before/after, row counts,
   and warnings for incompatible widget filters. Apply records a version for undo.

## Try it

- As Tara, open **Investigate changes**, leave net revenue / segment / last six months,
  and click **Investigate change**. Inspect contributions, unusual months, and SQL.
- Click **Download evidence** for a JSON report containing the exact inputs, dates,
  identity scope, numerical results, anomaly method, and supporting semantic queries/SQL.
- Switch to Meera and choose city or region. All three supporting queries use West
  access; marketing spend is excluded from her metric choices and refused by the API.
- As Arjun, open **My dashboard → Explore with controls**. Set a state filter to
  Maharashtra and preview it. CAC widgets explicitly warn that they cannot take that
  filter. Apply, inspect change history, then undo.
- In fake-mode chat, try **Analyze revenue changes**. It calls the same analysis tool.
  This scripted request uses its explicit default scope, not the dashboard filters.

## Calculation contract

Only semantic metrics with type `sum` support contribution analysis. Distinct counts
can overlap between groups, and ratios/growth cannot be added across arbitrary groups.
The selected and comparison periods must both fit within the warehouse date bounds.
Rows absent from a covered comparison bucket contribute zero; this assumes the demo
warehouse's date bounds represent complete ingestion. It is not an ingestion-quality check.
Group totals must reconcile within numerical tolerance; hitting the 500-row cap marks
the breakdown incomplete even if the numbers happen to match.

For each complete month, the anomaly baseline is the median of the preceding four to
six consecutive complete months. Its threshold width is:

```text
max(3.5 × 1.4826 × median absolute deviation, 5% × |baseline|, 0.000001)
```

Only previous months enter the baseline. A missing/null month resets it. A month is
flagged when its distance from the baseline exceeds the threshold. This is a transparent
exploratory rule, not a confidence interval, forecasting model, or causal explanation;
seasonality and growth can trigger it. The chart shows actuals and the median, with
orange points for signals. Detailed bands are included in the report.

## API and tools

- `GET /api/users/{id}/analysis-options`: permitted additive metrics and dimensions.
- `GET /api/users/{id}/dimensions/{dimension}/values`: scoped filter choices.
- `POST /api/users/{id}/analysis`: metric, dimension, time_range, compare, filters.
- `POST /api/users/{id}/dashboard/preview`: operations plus expected_dashboard; no write.
- `PATCH /api/users/{id}/dashboard`: the same body; validates, saves, and returns the view.
- `analyze_metric` is also available to the in-app agent and MCP clients.

Preview application checks the expected dashboard against the saved spec and returns
409 if it changed. Comparison and saving share a lock within the API process. This is
not a distributed transaction: the JSON store still needs a database or inter-process
locking before multiple workers or simultaneous MCP writers are production-safe.
Identity selection remains the demo's URL/SDA_USER mechanism, not authentication.

Implementation: `app/services/insights.py`, `app/main.py`, `app/agent/tools.py`,
`app/mcp_server.py`, and the frontend's `InvestigationPanel` / `DashboardControls`.
Tests cover independent SQL, reconciliation, access restrictions, missing history,
constant/zero baselines, spikes/dips, no future leakage, previews, conflicts, and undo.

## Resume wording

- Built an evidence-backed analytics investigation workflow over a governed DuckDB
  semantic layer, with period contribution decomposition, numerical reconciliation,
  per-user row restrictions, and downloadable query provenance.
- Implemented explainable time-series anomaly detection using trailing median/MAD
  baselines, with explicit handling of sparse history, partial periods, and zero baselines.
- Added preview-before-apply dashboard editing, stale-preview rejection, versioned undo,
  and a shared analysis tool for both an in-app LLM agent and external MCP clients.

These describe implemented engineering capabilities. They do not claim production
deployment, causal inference, or measured improvements in business outcomes.
