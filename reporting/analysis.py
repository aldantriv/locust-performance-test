"""Automated executive summary, failure insights, bottleneck hints, and optional baseline/resource analysis."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .models import EndpointStats, Insights, ReportData


def _fmt_ms(val: float | None) -> str:
    return f"{val:.0f} ms" if val is not None else "N/A"


def _detect_degradation(data: ReportData) -> list[str]:
    pts = [p for p in data.series if p.user_count > 0 or p.rps > 0]
    if len(pts) < 6:
        return []

    mid = len(pts) // 2
    first_half = pts[:mid]
    second_half = pts[mid:]

    p95_first = sum(p.p95_ms for p in first_half) / len(first_half)
    p95_second = sum(p.p95_ms for p in second_half) / len(second_half)
    rps_first = sum(p.rps for p in first_half) / len(first_half)
    rps_second = sum(p.rps for p in second_half) / len(second_half)
    users_first = sum(p.user_count for p in first_half) / len(first_half)
    users_second = sum(p.user_count for p in second_half) / len(second_half)

    notes: list[str] = []
    if p95_first > 0 and p95_second >= p95_first * 1.30 and (p95_second - p95_first) >= 20.0:
        pct = (p95_second - p95_first) / p95_first * 100.0
        notes.append(
            f"P95 latency increased by {pct:.1f}% in the second half of the run "
            f"({p95_first:.0f} ms -> {p95_second:.0f} ms)."
        )
    if rps_first > 0 and users_second >= users_first * 0.95 and rps_second <= rps_first * 0.75:
        pct = (rps_first - rps_second) / rps_first * 100.0
        notes.append(
            f"Throughput dropped by {pct:.1f}% in the second half ({rps_first:.2f} -> {rps_second:.2f} req/s) "
            f"without a corresponding drop in active users."
        )
    return notes


def _detect_bottlenecks_and_recommendations(data: ReportData) -> tuple[list[str], list[str]]:
    hints: list[str] = []
    recs: list[str] = []

    err_texts = " ".join(e.message.lower() for e in data.errors)
    if "timed out" in err_texts or "timeout" in err_texts:
        hints.append("Observed request/connection timeout failures exceeding configured timeout thresholds.")
        recs.append("Inspect backend response latency, database query plans, and connection pool saturation under load.")

    if any(code in err_texts for code in ("500", "502", "503", "504")):
        hints.append("Observed HTTP 5xx server/gateway errors during load execution.")
        recs.append("Review application server logs, worker concurrency limits, and upstream health checks.")

    if "429" in err_texts:
        hints.append("Observed HTTP 429 responses indicating active rate-limiting or throttling.")
        recs.append("Verify rate-limit allowances for authorized load-testing traffic.")

    if data.kpi.p50_ms and data.kpi.p95_ms and data.kpi.p50_ms > 0:
        tail_ratio = data.kpi.p95_ms / data.kpi.p50_ms
        if tail_ratio >= 3.0 and (data.kpi.p95_ms - data.kpi.p50_ms) >= 50.0:
            hints.append(
                f"High tail-latency spread detected (P95 is {tail_ratio:.1f}x higher than P50: "
                f"{data.kpi.p95_ms:.0f} ms vs {data.kpi.p50_ms:.0f} ms)."
            )
            recs.append("Profile slowest requests to check for GC pauses, lock contention, or cold cache misses.")

    if data.overview.execution_status == "INTERRUPTED":
        recs.append("Re-run the full scheduled duration to capture steady-state behavior before making capacity decisions.")

    if data.exceptions:
        hints.append(f"{len(data.exceptions)} Python exception(s) occurred in virtual user tasks.")
        recs.append("Check Locust exception tracebacks and fix script/environment errors before trusting metrics.")

    return hints, recs


def _load_baseline_comparison(environment: Any, data: ReportData) -> dict[str, Any] | None:
    opts = getattr(environment, "parsed_options", None)
    raw = getattr(opts, "baseline", None) or os.environ.get("LOCUST_BASELINE_FILE")
    if not raw:
        return None
    path = Path(str(raw))
    if not path.is_file():
        return None

    try:
        base = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(base, dict):
        return None

    metrics = []
    comparisons = [
        ("Throughput (Avg RPS)", data.kpi.avg_rps, base.get("avg_rps"), "req/s", "higher"),
        ("Median Latency (P50)", data.kpi.p50_ms, base.get("p50_ms"), "ms", "lower"),
        ("Tail Latency (P95)", data.kpi.p95_ms, base.get("p95_ms"), "ms", "lower"),
        ("Error Rate", data.kpi.error_rate_pct, base.get("error_rate_pct"), "%", "lower"),
    ]
    regressions: list[str] = []

    for label, curr_val, base_val, unit, better in comparisons:
        if curr_val is None or base_val is None:
            continue
        b_f = float(base_val)
        c_f = float(curr_val)
        delta = c_f - b_f
        pct = (delta / b_f * 100.0) if b_f != 0 else None

        regressed = False
        if better == "lower":
            if unit == "%" and delta >= 1.0:
                regressed = True
            elif unit == "ms" and b_f > 0 and (delta / b_f) >= 0.20 and delta >= 15.0:
                regressed = True
        elif better == "higher" and b_f > 0 and (delta / b_f) <= -0.20:
            regressed = True

        if regressed:
            regressions.append(f"{label} regressed from {b_f:.2f} {unit} to {c_f:.2f} {unit}.")

        metrics.append(
            {
                "label": label,
                "baseline": f"{b_f:.2f} {unit}",
                "current": f"{c_f:.2f} {unit}",
                "delta": f"{delta:+.2f} {unit}" + (f" ({pct:+.1f}%)" if pct is not None else ""),
                "status": "REGRESSION" if regressed else "OK",
            }
        )

    if not metrics:
        return None
    return {"source": path.name, "metrics": metrics, "regressions": regressions}


def _collect_resource_summary(environment: Any) -> dict[str, Any] | None:
    opts = getattr(environment, "parsed_options", None)
    raw = getattr(opts, "server_metrics", None) or os.environ.get("LOCUST_SERVER_METRICS")
    if raw and Path(str(raw)).is_file():
        try:
            payload = json.loads(Path(str(raw)).read_text(encoding="utf-8"))
            if isinstance(payload, dict) and payload:
                return payload
        except Exception:
            pass

    # Fallback: read lightweight load-generator process/host metrics via psutil if explicitly enabled.
    if getattr(opts, "include_system_metrics", False) or os.environ.get("LOCUST_INCLUDE_SYSTEM_METRICS") == "1":
        try:
            import psutil

            vm = psutil.virtual_memory()
            return {
                "source": "Load Generator Host (psutil)",
                "cpu_percent": psutil.cpu_percent(interval=None),
                "memory_percent": vm.percent,
                "memory_used_mb": round((vm.total - vm.available) / (1024 * 1024), 1),
            }
        except Exception:
            return None
    return None


def analyze_report_data(environment: Any, data: ReportData) -> Insights:
    """Populate Executive Summary, degradation analysis, bottleneck hints, and optional comparisons."""
    ov = data.overview
    kpi = data.kpi
    sla = data.sla

    slowest = sorted(
        [ep for ep in data.endpoints if ep.requests > 0],
        key=lambda e: (e.p95_ms or e.avg_ms or 0.0),
        reverse=True,
    )[:5]

    degradation_notes = _detect_degradation(data)
    bottleneck_hints, recommendations = _detect_bottlenecks_and_recommendations(data)
    baseline = _load_baseline_comparison(environment, data)
    resources = _collect_resource_summary(environment)

    summary: list[str] = []
    if kpi.total_requests == 0 and kpi.total_failures == 0:
        summary.append(
            f"Execution status: {ov.execution_status}. No requests were recorded against {ov.target_url} "
            f"(SLA evaluation: {sla.status})."
        )
    else:
        summary.append(
            f"Execution {ov.execution_status.lower()} over {ov.duration_label}: {kpi.total_requests:,} requests "
            f"at {kpi.avg_rps:.2f} avg req/s (peak {kpi.peak_rps:.2f} req/s) with {kpi.error_rate_pct:.2f}% error rate "
            f"({kpi.total_failures:,} failed)."
        )
        summary.append(
            f"Latency profile: P50 {_fmt_ms(kpi.p50_ms)}, Avg {_fmt_ms(kpi.avg_ms)}, "
            f"P95 {_fmt_ms(kpi.p95_ms)}, P99 {_fmt_ms(kpi.p99_ms)} (Actual Max: {_fmt_ms(kpi.actual_max_ms)})."
        )

    if sla.status == "PASSED":
        summary.append(f"Performance Quality Gate: PASSED ({len(sla.checks)} SLA check(s) met).")
    elif sla.status == "FAILED":
        summary.append(
            f"Performance Quality Gate: FAILED ({len(sla.violations)} SLA violation(s) — {sla.violations[0]})."
        )
    else:
        summary.append("Performance Quality Gate: NOT EVALUATED (no SLA thresholds configured).")

    if data.errors:
        top_err = data.errors[0]
        summary.append(
            f"Top failure: {top_err.method} {top_err.name} — {top_err.occurrences:,} occurrence(s) ({top_err.message[:90]})."
        )
    elif len(slowest) > 1:
        top_slow = slowest[0]
        summary.append(
            f"Slowest endpoint: {top_slow.method} {top_slow.name} (P95 {_fmt_ms(top_slow.p95_ms)}, Avg {_fmt_ms(top_slow.avg_ms)})."
        )

    if degradation_notes and len(summary) < 5:
        summary.append(degradation_notes[0])
    elif baseline and baseline.get("regressions") and len(summary) < 5:
        summary.append(f"Baseline regression: {baseline['regressions'][0]}")

    return Insights(
        executive_summary=summary[:5],
        slowest_endpoints=slowest,
        degradation_notes=degradation_notes,
        bottleneck_hints=bottleneck_hints,
        recommendations=recommendations,
        baseline_comparison=baseline,
        resource_summary=resources,
    )


def export_run_summary_json(data: ReportData) -> dict[str, Any]:
    """Serialize lightweight run summary for baseline/historical comparison."""
    return {
        "target_url": data.overview.target_url,
        "scenario_name": data.overview.scenario_name,
        "environment": data.overview.environment_name,
        "start_utc": data.overview.start_utc,
        "duration_seconds": round(data.overview.duration_seconds, 2),
        "total_requests": data.kpi.total_requests,
        "total_failures": data.kpi.total_failures,
        "error_rate_pct": round(data.kpi.error_rate_pct, 4),
        "avg_rps": round(data.kpi.avg_rps, 4),
        "peak_rps": round(data.kpi.peak_rps, 4),
        "p50_ms": data.kpi.p50_ms,
        "avg_ms": round(data.kpi.avg_ms, 2) if data.kpi.avg_ms is not None else None,
        "p95_ms": data.kpi.p95_ms,
        "p99_ms": data.kpi.p99_ms,
        "actual_max_ms": data.kpi.actual_max_ms,
        "sla_status": data.sla.status,
    }
