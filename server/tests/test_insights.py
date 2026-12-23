from datetime import date

import pytest

from app.agent.tools import Toolbox
from app.core.errors import AccessDeniedError, SemanticQueryError
from app.services.insights import AnalysisRequest, analyze_metric, detect_anomalies


def test_contributions_match_independent_sql_and_reconcile(layer):
    report = analyze_metric(layer, layer.user("tara"), AnalysisRequest())
    with layer.connect() as con:
        rows = con.execute("""
            SELECT c.segment,
                   SUM(CASE WHEN o.order_date >= DATE '2026-06-01'
                            THEN l.net_amount ELSE 0 END) AS current,
                   SUM(CASE WHEN o.order_date < DATE '2026-06-01'
                            THEN l.net_amount ELSE 0 END) AS previous
            FROM fact_order_lines l
            JOIN fact_orders o USING (order_id)
            JOIN dim_customer c USING (customer_id)
            WHERE o.status = 'delivered'
              AND o.order_date BETWEEN DATE '2025-12-01' AND DATE '2026-11-30'
            GROUP BY c.segment
        """).fetchall()
    expected = {r[0]: r[1:] for r in rows}
    assert report["reconciliation"]["ok"]
    assert report["current"] == pytest.approx(sum(r[1] for r in rows))
    for item in report["contributions"]:
        now, before = expected[item["value"]]
        assert item["current"] == pytest.approx(now)
        assert item["previous"] == pytest.approx(before)
        assert item["delta"] == pytest.approx(now - before)
    assert sum(c["delta"] for c in report["contributions"]) == pytest.approx(report["delta"])
    assert sum(c["share_of_net_change"] for c in report["contributions"]) == pytest.approx(1)
    assert len(report["evidence"]) == 3


def test_analysis_enforces_access_in_every_evidence_query(layer, store):
    user = layer.user("meera")
    report = analyze_metric(layer, user, AnalysisRequest(dimension="city"))
    assert {c["value"] for c in report["contributions"]} <= {"Mumbai", "Pune", "Ahmedabad", "Surat"}
    assert all("row-level access (meera)" in e["sql"] for e in report["evidence"])
    with pytest.raises(AccessDeniedError):
        analyze_metric(layer, user, AnalysisRequest(metric="marketing_spend", dimension="channel"))
    ok, error = Toolbox(layer, store, user).run(
        "analyze_metric", {"analysis": {"filters": [{"dimension": "region", "values": ["North"]}]}}
    )
    assert not ok and "Access denied" in error
    assert store.load(user.id) is None  # investigations never create or edit dashboards


@pytest.mark.parametrize("metric", ["orders", "aov", "cac", "revenue_growth_pct"])
def test_nonadditive_metrics_are_refused(layer, metric):
    with pytest.raises(SemanticQueryError, match="additive"):
        analyze_metric(layer, layer.user("tara"), AnalysisRequest(metric=metric))


def test_missing_comparison_coverage_is_not_reported_as_zero(layer):
    with pytest.raises(SemanticQueryError, match="full comparison period"):
        analyze_metric(
            layer, layer.user("tara"), AnalysisRequest(time_range={"preset": "all_time"})
        )


def test_empty_scope_has_no_fabricated_growth_or_anomalies(layer):
    report = analyze_metric(
        layer,
        layer.user("meera"),
        AnalysisRequest(filters=[{"dimension": "region", "op": "not_in", "values": ["West"]}]),
    )
    assert report["current"] == report["previous"] == report["delta"] == 0
    assert report["change_pct"] is None
    assert report["anomalies"]["flagged_count"] == report["anomalies"]["scored_count"] == 0
    assert report["contributions"] == []


def monthly(values):
    return [{"period": f"2026-{i + 1:02}-01", "net_revenue": v} for i, v in enumerate(values)]


def test_anomaly_rule_spike_dip_constant_and_no_future_leakage():
    rows = monthly([100, 100, 100, 100, 101, 200, 10])
    result = detect_anomalies(rows, "net_revenue", date(2026, 1, 1), date(2026, 7, 31))
    points = result["points"]
    assert all(p["status"] == "insufficient_history" for p in points[:4])
    assert not points[4]["flagged"]  # the 5% floor ignores tiny variation
    assert points[5]["direction"] == "spike" and points[6]["direction"] == "dip"
    short = detect_anomalies(rows[:6], "net_revenue", date(2026, 1, 1), date(2026, 6, 30))
    assert short["points"] == points[:6]


def test_partial_missing_and_null_months_break_the_baseline():
    rows = monthly([100, 100, 100, 100, 500])
    partial = detect_anomalies(rows, "net_revenue", date(2026, 1, 1), date(2026, 5, 15))
    assert partial["points"][-1]["status"] == "partial_month"
    assert not partial["points"][-1]["flagged"]
    missing = detect_anomalies(
        rows[:3] + rows[4:], "net_revenue", date(2026, 1, 1), date(2026, 5, 31)
    )
    assert missing["points"][-1]["status"] == "insufficient_history"
    rows[3]["net_revenue"] = None
    null = detect_anomalies(rows, "net_revenue", date(2026, 1, 1), date(2026, 5, 31))
    assert null["points"][-1]["status"] == "insufficient_history"


def test_zero_baseline_has_finite_signal():
    result = detect_anomalies(
        monthly([0, 0, 0, 0, 10]), "net_revenue", date(2026, 1, 1), date(2026, 5, 31)
    )
    assert result["points"][-1]["flagged"]
    assert result["points"][-1]["baseline"] == 0
