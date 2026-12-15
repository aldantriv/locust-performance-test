"""Data models serving as the single source of truth for HTML and PDF reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TestOverview:
    target_url: str
    scenario_name: str
    environment_name: str
    test_type: str
    start_utc: str
    end_utc: str
    local_timezone: str
    duration_seconds: float
    duration_label: str
    configured_users: int | str
    peak_users: int
    spawn_rate: float | None
    think_time: float
    connect_timeout: float
    response_timeout: float
    sampling_interval_sec: int
    execution_status: str  # COMPLETED | INTERRUPTED | NO TRAFFIC | EXECUTION ERROR
    execution_reason: str
    locustfile: str


@dataclass
class KpiSummary:
    total_requests: int
    total_failures: int
    success_rate_pct: float
    error_rate_pct: float
    avg_rps: float
    current_rps: float
    peak_rps: float
    fail_per_sec: float
    p50_ms: float | None
    avg_ms: float | None
    min_ms: float | None
    actual_max_ms: float | None
    p95_ms: float | None
    p99_ms: float | None


@dataclass
class TimeSeriesPoint:
    time_utc: str
    time_short: str
    rps: float
    fail_per_sec: float
    p50_ms: float
    p95_ms: float
    avg_ms: float
    user_count: int


@dataclass
class EndpointStats:
    method: str
    name: str
    requests: int
    failures: int
    success_rate_pct: float
    error_rate_pct: float
    median_ms: float | None
    avg_ms: float | None
    min_ms: float | None
    actual_max_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    avg_bytes: float
    rps: float
    fail_per_sec: float
    percentiles: dict[str, float | None] = field(default_factory=dict)
    sla_status: str = "NOT EVALUATED"


@dataclass
class ErrorEntry:
    method: str
    name: str
    message: str
    occurrences: int


@dataclass
class ExceptionEntry:
    count: int
    message: str
    traceback: str
    nodes: str


@dataclass
class SlaCheck:
    scope: str
    metric: str
    threshold: str
    actual: str
    status: str  # PASSED | FAILED | NOT EVALUATED
    passed: bool | None


@dataclass
class SlaEvaluation:
    status: str  # PASSED | FAILED | NOT EVALUATED
    checks: list[SlaCheck] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    config_source: str | None = None


@dataclass
class Insights:
    executive_summary: list[str] = field(default_factory=list)
    slowest_endpoints: list[EndpointStats] = field(default_factory=list)
    degradation_notes: list[str] = field(default_factory=list)
    bottleneck_hints: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    baseline_comparison: dict[str, Any] | None = None
    resource_summary: dict[str, Any] | None = None


@dataclass
class ReportData:
    overview: TestOverview
    kpi: KpiSummary
    series: list[TimeSeriesPoint]
    endpoints: list[EndpointStats]
    aggregated: EndpointStats
    errors: list[ErrorEntry]
    exceptions: list[ExceptionEntry]
    sla: SlaEvaluation
    insights: Insights
    percentile_bars: list[tuple[str, float | None, str]] = field(default_factory=list)
