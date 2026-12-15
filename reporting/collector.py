"""Collects and normalizes raw Locust statistics into a single ReportData source of truth."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import locust.stats as locust_stats
from locust.util.date import format_duration, format_utc_timestamp

from .models import (
    EndpointStats,
    ErrorEntry,
    ExceptionEntry,
    Insights,
    KpiSummary,
    ReportData,
    SlaEvaluation,
    TestOverview,
    TimeSeriesPoint,
)

PERCENTILE_KEYS: tuple[tuple[str, float], ...] = (
    ("p50", 0.50),
    ("p60", 0.60),
    ("p70", 0.70),
    ("p80", 0.80),
    ("p90", 0.90),
    ("p95", 0.95),
    ("p99", 0.99),
)


def _short_time(ts: str) -> str:
    if "T" in ts:
        return ts.split("T", 1)[1].rstrip("Z")[:8]
    return ts[-8:]


def _bounded_percentile(entry: Any, pct: float) -> float | None:
    """Return percentile clamped to [min, actual_max] so rounded buckets never exceed actual max."""
    if int(entry.num_requests) == 0 or not entry.response_times:
        return None
    raw = entry.get_response_time_percentile(pct)
    if raw is None:
        return None
    val = float(raw)
    actual_max = float(entry.max_response_time or 0)
    if actual_max > 0 and val > actual_max:
        val = actual_max
    if entry.min_response_time is not None and val < float(entry.min_response_time):
        val = float(entry.min_response_time)
    return val


def _build_endpoint_stats(entry: Any) -> EndpointStats:
    reqs = int(entry.num_requests)
    fails = int(entry.num_failures)
    error_pct = (fails / reqs * 100.0) if reqs > 0 else (100.0 if fails > 0 else 0.0)
    success_pct = max(0.0, 100.0 - error_pct) if (reqs > 0 or fails > 0) else 0.0

    has_rt = reqs > 0 and bool(entry.response_times)
    actual_max = float(entry.max_response_time) if has_rt else None
    min_ms = float(entry.min_response_time) if (has_rt and entry.min_response_time is not None) else None
    avg_ms = float(entry.avg_response_time) if has_rt else None
    med_ms = float(entry.median_response_time) if has_rt else None

    pcts: dict[str, float | None] = {
        label: _bounded_percentile(entry, q) for label, q in PERCENTILE_KEYS
    }
    # Use exact unrounded max for p100 / Actual Max to keep KPI, charts, and tables 100% consistent.
    pcts["max"] = actual_max

    return EndpointStats(
        method=str(entry.method or "REQ"),
        name=str(entry.name),
        requests=reqs,
        failures=fails,
        success_rate_pct=success_pct,
        error_rate_pct=error_pct,
        median_ms=med_ms,
        avg_ms=avg_ms,
        min_ms=min_ms,
        actual_max_ms=actual_max,
        p95_ms=pcts["p95"],
        p99_ms=pcts["p99"],
        avg_bytes=float(entry.avg_content_length or 0.0),
        rps=float(entry.total_rps or 0.0),
        fail_per_sec=float(entry.total_fail_per_sec or 0.0),
        percentiles=pcts,
    )


def _detect_execution_status(
    environment: Any,
    num_reqs: int,
    num_fails: int,
    exceptions: list[ExceptionEntry],
    elapsed_sec: float,
    configured_run_time: float | None,
) -> tuple[str, str]:
    runner = environment.runner
    interrupted = bool(getattr(environment, "_report_interrupted", False))

    if exceptions:
        return "EXECUTION ERROR", f"{len(exceptions)} unhandled runtime exception(s) occurred during execution."

    if num_reqs == 0 and num_fails == 0:
        if interrupted:
            return "INTERRUPTED", "Test was stopped before any requests were sent."
        return "NO TRAFFIC", "No requests were recorded during the test window."

    if interrupted:
        return "INTERRUPTED", "Test execution was interrupted before completion."

    if (
        configured_run_time
        and configured_run_time >= 5.0
        and getattr(runner, "state", "") in ("stopped", "stopping")
        and elapsed_sec < configured_run_time * 0.85
    ):
        return (
            "INTERRUPTED",
            f"Stopped early after {elapsed_sec:.1f}s (configured run-time: {configured_run_time:.0f}s).",
        )

    return "COMPLETED", "Test execution finished normally."


def collect_report_data(environment: Any) -> ReportData:
    """Build a complete, consistent ReportData snapshot from the Locust environment."""
    runner = environment.runner
    req_stats = runner.stats
    total = req_stats.total
    opts = getattr(environment, "parsed_options", None)

    start_ts = float(req_stats.start_time or time.time())
    last_req_ts = float(req_stats.last_request_timestamp) if req_stats.last_request_timestamp else None
    recorded_end_ts = getattr(environment, "_report_end_ts", None)
    end_ts = float(last_req_ts or recorded_end_ts or time.time())
    if end_ts < start_ts:
        end_ts = start_ts

    start_utc = format_utc_timestamp(start_ts)
    end_utc = format_utc_timestamp(end_ts)
    elapsed_sec = max(0.0, end_ts - start_ts)
    duration_label = format_duration(start_ts, end_ts)

    local_tz = datetime.now().astimezone().tzname() or "UTC"
    if not local_tz or len(local_tz) > 12:
        offset = datetime.now(timezone.utc).astimezone().strftime("%z")
        local_tz = f"UTC{offset[:3]}:{offset[3:]}" if offset else "UTC"

    if req_stats.history and req_stats.history[-1]["time"] < end_utc:
        locust_stats.update_stats_history(runner, end_utc)

    series: list[TimeSeriesPoint] = []
    for h in req_stats.history:
        t_utc = str(h.get("time", ""))
        series.append(
            TimeSeriesPoint(
                time_utc=t_utc,
                time_short=_short_time(t_utc),
                rps=float(h.get("current_rps", [0, 0])[1] or 0.0),
                fail_per_sec=float(h.get("current_fail_per_sec", [0, 0])[1] or 0.0),
                p50_ms=float(h.get("response_time_percentile_0.5", [0, 0])[1] or 0.0),
                p95_ms=float(h.get("response_time_percentile_0.95", [0, 0])[1] or 0.0),
                avg_ms=float(h.get("total_avg_response_time", [0, 0])[1] or 0.0),
                user_count=int(h.get("user_count", [0, 0])[1] or 0),
            )
        )

    endpoints = [_build_endpoint_stats(e) for e in locust_stats.sort_stats(req_stats.entries)]
    aggregated = _build_endpoint_stats(total)
    aggregated.method = "TOTAL"

    errors = [
        ErrorEntry(
            method=str(err.method or "ERR"),
            name=str(err.name),
            message=str(err.parse_error(err.error)),
            occurrences=int(err.occurrences),
        )
        for err in sorted(req_stats.errors.values(), key=lambda x: x.occurrences, reverse=True)
    ]

    exceptions = [
        ExceptionEntry(
            count=int(exc.get("count", 0)),
            message=str(exc.get("msg", "")),
            traceback=str(exc.get("traceback", "")),
            nodes=", ".join(exc.get("nodes", [])),
        )
        for exc in runner.exceptions.values()
    ]

    peak_users = max([p.user_count for p in series] + [int(getattr(runner, "user_count", 0) or 0)])
    configured_users = getattr(opts, "num_users", None) or peak_users or "-"
    configured_run_time = getattr(opts, "run_time", None)
    if isinstance(configured_run_time, str):
        try:
            from locust.util.timespan import parse_timespan

            configured_run_time = float(parse_timespan(configured_run_time))
        except Exception:
            configured_run_time = None

    exec_status, exec_reason = _detect_execution_status(
        environment,
        aggregated.requests,
        aggregated.failures,
        exceptions,
        elapsed_sec,
        float(configured_run_time) if configured_run_time else None,
    )

    host = environment.host
    if not host and getattr(runner, "user_classes", None):
        hosts = {getattr(u, "host", None) for u in runner.user_classes if getattr(u, "host", None)}
        if len(hosts) == 1:
            host = next(iter(hosts))

    locustfile_name = str(getattr(environment, "locustfile", None) or "locustfile.py")
    scenario_name = Path(locustfile_name).stem
    env_name = str(getattr(opts, "test_env", None) or os.environ.get("LOCUST_TEST_ENV") or "local")
    test_type = str(getattr(opts, "test_type", None) or os.environ.get("LOCUST_TEST_TYPE") or "Stress Test")

    overview = TestOverview(
        target_url=str(host or "(target host not set)"),
        scenario_name=scenario_name,
        environment_name=env_name,
        test_type=test_type,
        start_utc=start_utc,
        end_utc=end_utc,
        local_timezone=local_tz,
        duration_seconds=elapsed_sec,
        duration_label=duration_label,
        configured_users=configured_users,
        peak_users=peak_users,
        spawn_rate=float(opts.spawn_rate) if getattr(opts, "spawn_rate", None) else None,
        think_time=float(getattr(opts, "think_time", 1.0)),
        connect_timeout=float(getattr(opts, "connect_timeout", 5.0)),
        response_timeout=float(getattr(opts, "response_timeout", 10.0)),
        sampling_interval_sec=int(locust_stats.HISTORY_STATS_INTERVAL_SEC),
        execution_status=exec_status,
        execution_reason=exec_reason,
        locustfile=locustfile_name,
    )

    peak_rps = max([p.rps for p in series] + [aggregated.rps]) if aggregated.requests > 0 else 0.0
    kpi = KpiSummary(
        total_requests=aggregated.requests,
        total_failures=aggregated.failures,
        success_rate_pct=aggregated.success_rate_pct,
        error_rate_pct=aggregated.error_rate_pct,
        avg_rps=aggregated.rps,
        current_rps=float(getattr(total, "current_rps", 0.0) or 0.0),
        peak_rps=peak_rps,
        fail_per_sec=aggregated.fail_per_sec,
        p50_ms=aggregated.median_ms,
        avg_ms=aggregated.avg_ms,
        min_ms=aggregated.min_ms,
        actual_max_ms=aggregated.actual_max_ms,
        p95_ms=aggregated.p95_ms,
        p99_ms=aggregated.p99_ms,
    )

    bar_colors = {
        "p50": "#10b981",
        "p60": "#14b8a6",
        "p70": "#06b6d4",
        "p80": "#0ea5e9",
        "p90": "#3b82f6",
        "p95": "#6366f1",
        "p99": "#f59e0b",
        "max": "#ef4444",
    }
    percentile_bars = [
        ("Actual Max" if k == "max" else k, aggregated.percentiles.get(k), bar_colors[k])
        for k in ("p50", "p60", "p70", "p80", "p90", "p95", "p99", "max")
    ]

    return ReportData(
        overview=overview,
        kpi=kpi,
        series=series,
        endpoints=endpoints,
        aggregated=aggregated,
        errors=errors,
        exceptions=exceptions,
        sla=SlaEvaluation(status="NOT EVALUATED"),
        insights=Insights(),
        percentile_bars=percentile_bars,
    )
