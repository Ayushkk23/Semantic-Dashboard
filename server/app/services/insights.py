"""Explain changes with governed queries and a reproducible, non-causal anomaly rule."""

from __future__ import annotations

import calendar
import math
import statistics
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import Field

from app.core.errors import SemanticQueryError
from app.semantic.compiler import MAX_ROWS, check_metric
from app.semantic.layer import SemanticLayer
from app.semantic.model import User
from app.semantic.query import Filter, SemanticQuery, Strict, TimeRange


class AnalysisRequest(Strict):
    metric: str = Field(default="net_revenue", max_length=80)
    dimension: str = Field(default="segment", max_length=80)
    time_range: TimeRange = Field(default_factory=lambda: TimeRange(preset="last_6_months"))
    compare: Literal["previous_period", "previous_year"] = "previous_period"
    filters: list[Filter] = Field(default_factory=list, max_length=12)


def detect_anomalies(rows: list[dict], metric: str, start: date, end: date) -> dict:
    """Trailing six-month median/MAD; no future data and no partial-month scoring.

    Missing or null months break the baseline instead of being invented as zero.
    The 5% floor keeps a constant baseline from flagging tiny rounding changes.
    """
    history: list[float] = []
    points: list[dict] = []
    previous_month: int | None = None
    for row in sorted(rows, key=lambda item: item["period"]):
        day = date.fromisoformat(str(row["period"]))
        month_end = date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])
        month = day.year * 12 + day.month
        if previous_month is not None and month != previous_month + 1:
            history = []
        previous_month = month
        value = row.get(metric)
        complete = day >= start and month_end <= end
        point = {
            "period": str(day),
            "value": value,
            "baseline": None,
            "lower": None,
            "upper": None,
            "flagged": False,
            "direction": None,
            "history_months": len(history[-6:]),
            "status": "insufficient_history",
        }
        if not complete or value is None:
            point["status"] = "partial_month" if not complete else "missing_value"
            history = []
        else:
            if len(history) >= 4:
                baseline = statistics.median(history[-6:])
                mad = statistics.median(abs(v - baseline) for v in history[-6:])
                width = max(3.5 * 1.4826 * mad, abs(baseline) * 0.05, 1e-6)
                flagged = abs(value - baseline) > width
                point.update(
                    baseline=round(baseline, 6),
                    lower=round(baseline - width, 6),
                    upper=round(baseline + width, 6),
                    flagged=flagged,
                    direction=("spike" if value > baseline else "dip") if flagged else None,
                    status="scored",
                )
            history.append(float(value))
        points.append(point)
    return {
        "points": points,
        "flagged_count": sum(p["flagged"] for p in points),
        "scored_count": sum(p["status"] == "scored" for p in points),
        "method": "Trailing median of up to 6 complete months; at least 4 required. "
        "Flag when distance exceeds max(3.5 × 1.4826 × MAD, 5% of |median|). "
        "MAD is the median absolute deviation. Partial and missing months are not scored.",
        "limitation": "Exploratory signals, not forecasts or proof of a cause. "
        "Seasonality and sustained growth can also trigger this rule.",
    }


def analyze_metric(layer: SemanticLayer, user: User, request: AnalysisRequest) -> dict:
    check_metric(layer.model, request.metric)
    metric = layer.model.metrics[request.metric]
    # Distinct counts overlap across some dimensions; ratios and growth are not additive.
    if metric.type != "sum":
        raise SemanticQueryError(
            "Change attribution requires an additive sum metric, such as net_revenue, "
            "gross_revenue, discounts, units, or marketing_spend. Ratios and distinct "
            "counts cannot safely be added across arbitrary groups."
        )
    base = dict(metrics=[request.metric], filters=request.filters, time_range=request.time_range)
    total_query = SemanticQuery(**base, compare=request.compare)
    group_query = SemanticQuery(**base, dimensions=[request.dimension], compare=request.compare)
    # Compile both before executing, including mandatory row access and dimension checks.
    compiled = layer.compile(total_query, user)
    layer.compile(group_query, user)
    start, end = compiled.time_range
    previous = compiled.previous_range
    assert previous is not None
    ctx = layer.context
    if start < ctx.min_date or end > ctx.max_date:
        raise SemanticQueryError(
            "The selected period must fit entirely inside the warehouse dates."
        )
    if previous[0] < ctx.min_date or previous[1] > ctx.max_date:
        raise SemanticQueryError(
            "The warehouse does not cover the full comparison period. Choose a shorter "
            "or later period so missing history is not mistaken for zero activity."
        )
    totals = layer.run(total_query, user)
    groups = layer.run(group_query, user)
    # A separate twelve-month context makes a six-month comparison useful for anomaly detection.
    trend_start = date(end.year - 1, end.month, 1)
    trend_start = date(trend_start.year + (trend_start.month == 12), trend_start.month % 12 + 1, 1)
    trend_start = max(trend_start, ctx.min_date)
    trend_query = SemanticQuery(
        metrics=[request.metric],
        filters=request.filters,
        grain="month",
        time_range=TimeRange(start=trend_start, end=end),
    )
    trend = layer.run(trend_query, user)
    name = request.metric
    prev_name = f"{name}__previous"
    total_row = totals.rows[0] if totals.rows else {}
    # SUM on no matching rows is null; within known coverage it represents no activity.
    current = float(total_row.get(name) or 0)
    prior = float(total_row.get(prev_name) or 0)
    delta = current - prior
    contributions = []
    for row in groups.rows:
        now = float(row.get(name) or 0)
        before = float(row.get(prev_name) or 0)
        contributions.append(
            {
                "value": row[request.dimension],
                "current": now,
                "previous": before,
                "delta": round(now - before, 6),
                "change_pct": (now / before - 1) if before else None,
                "share_of_net_change": ((now - before) / delta) if abs(delta) > 1e-6 else None,
            }
        )
    contributions.sort(key=lambda item: (-abs(item["delta"]), str(item["value"])))
    group_current = sum(item["current"] for item in contributions)
    group_previous = sum(item["previous"] for item in contributions)
    reconciled = (
        len(groups.rows) < MAX_ROWS
        and math.isclose(group_current, current, rel_tol=1e-8, abs_tol=0.01)
        and math.isclose(group_previous, prior, rel_tol=1e-8, abs_tol=0.01)
    )
    notes = [
        "Contributions describe where the arithmetic change occurred, not why it happened.",
        "Shares are signed shares of the net change; offsets can make them negative or over 100%.",
        "Anomaly history uses up to twelve months ending with the selected period, "
        "with the same filters.",
    ]
    if not reconciled:
        notes.append(
            "Breakdown is incomplete or does not reconcile with totals. "
            "Do not treat these groups as a complete explanation."
        )
    if not groups.rows:
        notes.append("No activity matches these filters in either comparison period.")
    return {
        "user": user.id,
        "access": user.access_summary(),
        "generated_at": datetime.now(UTC).isoformat(),
        "request": request.model_dump(mode="json"),
        "metric": {"name": name, "label": metric.label, "format": metric.format},
        "dimension": {
            "name": request.dimension,
            "label": layer.model.dimensions[request.dimension].label,
        },
        "current": current,
        "previous": prior,
        "delta": round(delta, 6),
        "change_pct": (current / prior - 1) if prior else None,
        "time_range": {"start": str(start), "end": str(end)},
        "previous_range": {"start": str(previous[0]), "end": str(previous[1])},
        "contributions": contributions,
        "reconciliation": {
            "ok": reconciled,
            "group_count": len(groups.rows),
            "residual": round(delta - (group_current - group_previous), 6),
        },
        "anomalies": detect_anomalies(trend.rows, name, trend_start, end),
        "notes": notes,
        "evidence": [
            {"name": label, "query": query.model_dump(mode="json"), **result.to_dict()}
            for label, query, result in (
                ("Totals", total_query, totals),
                ("Contributors", group_query, groups),
                ("Monthly history", trend_query, trend),
            )
        ],
    }
