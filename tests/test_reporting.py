"""Comprehensive verification suite for the modular reporting system.

Tests data accuracy against raw Locust stats, SLA/SLO quality gates, zero-request &
interrupted states, multiple endpoints, large datasets, baseline regression, and PDF export.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from locust.env import Environment  # noqa: E402
from locust.runners import LocalRunner  # noqa: E402
from locust.stats import RequestStats  # noqa: E402

from reporting import build_html_report, build_report_data, convert_html_to_pdf  # noqa: E402
from reporting.html_renderer import render_html_from_data  # noqa: E402


def _make_env(
    *,
    host: str = "http://127.0.0.1:8080",
    num_users: int = 10,
    spawn_rate: float = 2.0,
    run_time: float | None = 60.0,
    sla_config: str = "",
    baseline: str = "",
    include_system_metrics: bool = False,
) -> Environment:
    env = Environment(user_classes=[], host=host)
    env.locustfile = "locustfile.py"
    env.parsed_options = SimpleNamespace(
        num_users=num_users,
        spawn_rate=spawn_rate,
        run_time=run_time,
        think_time=1.0,
        connect_timeout=5.0,
        response_timeout=10.0,
        sla_config=sla_config,
        baseline=baseline,
        server_metrics="",
        include_system_metrics=include_system_metrics,
        test_env="staging",
        test_type="Stress Test",
    )
    env.runner = LocalRunner(env)
    return env


def test_zero_requests_and_not_evaluated_sla() -> None:
    print("[1/6] Testing zero requests & NOT EVALUATED SLA state...")
    env = _make_env()
    env.runner.stats.total.start_time = time.time() - 5.0
    env.runner.stats.total.last_request_timestamp = None

    data = build_report_data(env)
    assert data.overview.execution_status == "NO TRAFFIC"
    assert data.sla.status == "NOT EVALUATED"
    assert data.kpi.total_requests == 0
    assert data.kpi.p50_ms is None and data.kpi.actual_max_ms is None

    html_out = render_html_from_data(data, show_download_link=False, is_pdf=False)
    assert "EXECUTION: NO TRAFFIC" in html_out
    assert "SLA: NOT EVALUATED" in html_out
    assert "No latency samples recorded" in html_out


def test_interrupted_run_detection() -> None:
    print("[2/6] Testing interrupted run detection...")
    env = _make_env(run_time=60.0)
    now = time.time()
    env.runner.stats.total.start_time = now - 10.0
    env.runner.stats.log_request("GET", "GET Homepage", 45, 512)
    env.runner.stats.total.last_request_timestamp = now
    env.runner.state = "stopped"

    data = build_report_data(env)
    assert data.overview.execution_status == "INTERRUPTED"
    assert "Stopped early" in data.overview.execution_reason


def test_raw_stats_parity_and_actual_max() -> None:
    print("[3/6] Testing raw Locust stats parity (actual max vs bucketed p100, RPS, percentiles)...")
    env = _make_env(run_time=10.0)
    stats: RequestStats = env.runner.stats
    now = time.time()
    stats.total.start_time = now - 10.0

    # 242 ms is unrounded; Locust bucket_response_time(242) rounds to 240 ms in p100.
    for rt in (27, 45, 57, 86, 130, 180, 242):
        stats.log_request("GET", "GET Homepage", rt, 1024)
    stats.total.last_request_timestamp = now
    stats.history = [
        {
            "time": "2026-12-15T07:00:00Z",
            "current_rps": ["2026-12-15T07:00:00Z", 2.5],
            "current_fail_per_sec": ["2026-12-15T07:00:00Z", 0.0],
            "response_time_percentile_0.5": ["2026-12-15T07:00:00Z", 57],
            "response_time_percentile_0.95": ["2026-12-15T07:00:00Z", 240],
            "total_avg_response_time": ["2026-12-15T07:00:00Z", 109.5],
            "user_count": ["2026-12-15T07:00:00Z", 5],
        },
        {
            "time": "2026-12-15T07:00:05Z",
            "current_rps": ["2026-12-15T07:00:05Z", 4.2],
            "current_fail_per_sec": ["2026-12-15T07:00:05Z", 0.0],
            "response_time_percentile_0.5": ["2026-12-15T07:00:05Z", 57],
            "response_time_percentile_0.95": ["2026-12-15T07:00:05Z", 240],
            "total_avg_response_time": ["2026-12-15T07:00:05Z", 109.5],
            "user_count": ["2026-12-15T07:00:05Z", 10],
        },
    ]

    data = build_report_data(env)
    raw_total = stats.total

    assert data.kpi.total_requests == raw_total.num_requests == 7
    assert data.kpi.total_failures == raw_total.num_failures == 0
    assert data.kpi.actual_max_ms == float(raw_total.max_response_time) == 242.0
    assert data.aggregated.percentiles["max"] == 242.0
    assert abs(data.kpi.avg_rps - float(raw_total.total_rps)) < 1e-9
    assert data.kpi.peak_rps == 4.2
    assert data.overview.peak_users == 10
    # 0% error without SLA config MUST remain NOT EVALUATED (never PASSED).
    assert data.sla.status == "NOT EVALUATED"
    assert data.overview.execution_status == "COMPLETED"


def test_sla_validation_and_baseline_regression(tmp: Path) -> None:
    print("[4/6] Testing SLA quality gate (global + per-endpoint) and baseline regression...")
    sla_file = tmp / "sla.json"
    sla_file.write_text(
        json.dumps(
            {
                "global": {"error_rate_pct": 1.0, "p95_ms": 150, "min_rps": 0.1},
                "endpoints": {"GET /checkout": {"p95_ms": 100}},
            }
        ),
        encoding="utf-8",
    )
    baseline_file = tmp / "baseline.json"
    baseline_file.write_text(
        json.dumps({"avg_rps": 10.0, "p50_ms": 30.0, "p95_ms": 80.0, "error_rate_pct": 0.0}),
        encoding="utf-8",
    )

    env = _make_env(run_time=10.0, sla_config=str(sla_file), baseline=str(baseline_file), include_system_metrics=True)
    now = time.time()
    env.runner.stats.total.start_time = now - 5.0
    for rt in (40, 50, 60, 210, 220):
        env.runner.stats.log_request("GET", "GET /checkout", rt, 512)
    env.runner.stats.log_error("GET", "GET /checkout", RuntimeError("HTTP 503 Service Unavailable"))
    env.runner.stats.total.last_request_timestamp = now

    data = build_report_data(env)
    assert data.sla.status == "FAILED"
    assert len(data.sla.violations) >= 2
    assert data.endpoints[0].sla_status == "FAILED"
    assert data.insights.baseline_comparison is not None
    assert len(data.insights.baseline_comparison["regressions"]) >= 1
    assert data.insights.resource_summary is not None


def test_multiple_endpoints_large_dataset_and_pdf(tmp: Path) -> None:
    print("[5/6] Testing 25 endpoints, 120-point time series, degradation signals, and multi-page PDF...")
    env = _make_env(run_time=120.0, num_users=50)
    stats = env.runner.stats
    now = time.time()
    stats.total.start_time = now - 120.0

    for i in range(25):
        ep_name = f"/api/v1/resource-{i:02d}"
        for j in range(12):
            stats.log_request("GET", ep_name, 30 + i * 10 + (j * 2), 1024 + i * 16)
        if i in (3, 19):
            stats.log_error("GET", ep_name, TimeoutError("Read timed out"))
    stats.total.last_request_timestamp = now

    # 120 history points showing latency degradation in second half
    stats.history = [
        {
            "time": f"2026-12-15T07:{t // 60:02d}:{t % 60:02d}Z",
            "current_rps": ["", 20.0 if t < 60 else 12.0],
            "current_fail_per_sec": ["", 0.0 if t < 60 else 0.5],
            "response_time_percentile_0.5": ["", 50 if t < 60 else 110],
            "response_time_percentile_0.95": ["", 120 if t < 60 else 280],
            "total_avg_response_time": ["", 70 if t < 60 else 160],
            "user_count": ["", min(50, t + 1)],
        }
        for t in range(120)
    ]

    data = build_report_data(env)
    assert len(data.endpoints) == 25
    assert len(data.insights.slowest_endpoints) == 5
    assert data.insights.degradation_notes, "Expected degradation signal to be detected"
    assert data.insights.bottleneck_hints, "Expected timeout bottleneck hint"

    html_doc = render_html_from_data(data, show_download_link=True, is_pdf=False)
    assert "Concurrent Users Over Time" in html_doc
    assert 'id="ep-search"' in html_doc
    assert 'command="--sort"' in html_doc

    pdf_html = render_html_from_data(data, show_download_link=False, is_pdf=True)
    html_file = tmp / "large_report.html"
    html_file.write_text(pdf_html, encoding="utf-8")
    pdf_file = convert_html_to_pdf(html_file, tmp / "large_report.pdf")
    assert pdf_file.is_file() and pdf_file.stat().st_size > 10_000
    assert pdf_file.read_bytes().startswith(b"%PDF-")


def test_cli_fail_on_sla_exit_code(tmp: Path) -> None:
    print("[6/6] Testing --fail-on-sla exits nonzero on SLA violation even with 0% HTTP errors...")
    sla_file = tmp / "strict_sla.json"
    sla_file.write_text(json.dumps({"global": {"min_rps": 99999.0}}), encoding="utf-8")

    # Run against unreachable port? No, we want 0% HTTP errors? We can use --sla-config with min_rps=99999
    # against a quick local dummy server!
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class QuietSrv(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True
        def handle_error(self, *a): pass

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"OK")

    srv = QuietSrv(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    host = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        res = subprocess.run(
            [
                sys.executable, "-m", "locust", "--headless",
                "--host", host, "--users", "1", "--spawn-rate", "1", "--run-time", "2s",
                "--think-time", "0.2", "--sla-config", str(sla_file), "--fail-on-sla",
                "--html", str(tmp / "sla_fail.html"),
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert res.returncode != 0, "Expected nonzero exit code when --fail-on-sla triggers"
        assert (tmp / "sla_fail.html").is_file() and (tmp / "sla_fail.pdf").is_file()
        assert "SLA: FAILED" in (tmp / "sla_fail.html").read_text(encoding="utf-8")
    finally:
        srv.server_close()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="locust_reporting_test_") as tmp_dir:
        tmp = Path(tmp_dir)
        test_zero_requests_and_not_evaluated_sla()
        test_interrupted_run_detection()
        test_raw_stats_parity_and_actual_max()
        test_sla_validation_and_baseline_regression(tmp)
        test_multiple_endpoints_large_dataset_and_pdf(tmp)
        test_cli_fail_on_sla_exit_code(tmp)

    print("ALL REPORTING AUDIT TESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
