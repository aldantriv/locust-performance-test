"""Configurable SLA/SLO quality gate evaluator (global and per-endpoint)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .models import EndpointStats, ReportData, SlaCheck, SlaEvaluation

METRIC_LABELS: dict[str, tuple[str, str, str]] = {
    "error_rate_pct": ("Error Rate", "<=", "%"),
    "p50_ms": ("Median Latency (P50)", "<=", "ms"),
    "p95_ms": ("P95 Latency", "<=", "ms"),
    "p99_ms": ("P99 Latency", "<=", "ms"),
    "avg_ms": ("Average Latency", "<=", "ms"),
    "max_ms": ("Max Latency", "<=", "ms"),
    "min_rps": ("Min Throughput", ">=", "req/s"),
}


def resolve_sla_config_path(environment: Any) -> Path | None:
    opts = getattr(environment, "parsed_options", None)
    raw = getattr(opts, "sla_config", None) or os.environ.get("LOCUST_SLA_CONFIG")
    if raw:
        path = Path(str(raw))
        return path if path.is_file() else None
    default_path = Path("sla.json")
    return default_path if default_path.is_file() else None


def load_sla_config(path: Path | None) -> dict[str, Any] | None:
    if not path or not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid SLA config format in {path}: expected JSON object.")
    return data


def _extract_metric_value(ep: EndpointStats, key: str) -> float | None:
    mapping = {
        "error_rate_pct": ep.error_rate_pct if (ep.requests > 0 or ep.failures > 0) else None,
        "p50_ms": ep.median_ms,
        "p95_ms": ep.p95_ms,
        "p99_ms": ep.p99_ms,
        "avg_ms": ep.avg_ms,
        "max_ms": ep.actual_max_ms,
        "min_rps": ep.rps if ep.requests > 0 else None,
    }
    return mapping.get(key)


def _evaluate_rules(scope: str, ep: EndpointStats, rules: dict[str, Any]) -> tuple[list[SlaCheck], list[str]]:
    checks: list[SlaCheck] = []
    violations: list[str] = []

    for metric_key, threshold_raw in rules.items():
        if metric_key not in METRIC_LABELS or threshold_raw is None:
            continue
        label, op, unit = METRIC_LABELS[metric_key]
        threshold = float(threshold_raw)
        actual = _extract_metric_value(ep, metric_key)

        if actual is None:
            checks.append(
                SlaCheck(
                    scope=scope,
                    metric=label,
                    threshold=f"{op} {threshold:g} {unit}",
                    actual="N/A",
                    status="NOT EVALUATED",
                    passed=None,
                )
            )
            continue

        passed = (actual <= threshold) if op == "<=" else (actual >= threshold)
        status = "PASSED" if passed else "FAILED"
        actual_str = f"{actual:.2f} {unit}" if unit in ("%", "req/s") else f"{actual:.1f} {unit}"
        checks.append(
            SlaCheck(
                scope=scope,
                metric=label,
                threshold=f"{op} {threshold:g} {unit}",
                actual=actual_str,
                status=status,
                passed=passed,
            )
        )
        if not passed:
            violations.append(f"[{scope}] {label} {actual_str} violated threshold ({op} {threshold:g} {unit}).")

    return checks, violations


def evaluate_sla(data: ReportData, sla_config: dict[str, Any] | None, config_source: str | None = None) -> SlaEvaluation:
    """Evaluate global and per-endpoint SLA rules against collected ReportData."""
    if not sla_config:
        return SlaEvaluation(status="NOT EVALUATED", checks=[], violations=[], config_source=None)

    global_rules = sla_config.get("global") if isinstance(sla_config.get("global"), dict) else {}
    endpoint_rules = sla_config.get("endpoints") if isinstance(sla_config.get("endpoints"), dict) else {}

    all_checks: list[SlaCheck] = []
    all_violations: list[str] = []

    if global_rules:
        g_checks, g_violations = _evaluate_rules("Global", data.aggregated, global_rules)
        all_checks.extend(g_checks)
        all_violations.extend(g_violations)

    for ep in data.endpoints:
        matched_rules = (
            endpoint_rules.get(ep.name)
            or endpoint_rules.get(f"{ep.method} {ep.name}")
            or {}
        )
        if not isinstance(matched_rules, dict) or not matched_rules:
            ep.sla_status = "NOT EVALUATED"
            continue

        ep_checks, ep_violations = _evaluate_rules(ep.name, ep, matched_rules)
        all_checks.extend(ep_checks)
        all_violations.extend(ep_violations)

        evaluated = [c for c in ep_checks if c.passed is not None]
        if not evaluated:
            ep.sla_status = "NOT EVALUATED"
        elif all(c.passed for c in evaluated):
            ep.sla_status = "PASSED"
        else:
            ep.sla_status = "FAILED"

    evaluated_all = [c for c in all_checks if c.passed is not None]
    if not all_checks or not evaluated_all:
        overall_status = "NOT EVALUATED"
        data.aggregated.sla_status = "NOT EVALUATED"
    elif all(c.passed for c in evaluated_all):
        overall_status = "PASSED"
        data.aggregated.sla_status = "PASSED"
    else:
        overall_status = "FAILED"
        data.aggregated.sla_status = "FAILED"

    return SlaEvaluation(
        status=overall_status,
        checks=all_checks,
        violations=all_violations,
        config_source=config_source,
    )
