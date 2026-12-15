# Locust Performance Test

A performance and stress testing project migrated from Apache JMeter ([`reference/triv-web-stress-test.jmx`](reference/triv-web-stress-test.jmx)) to **Locust `2.47.0` (Python 3.12)**. It supports interactive execution via the **Web UI**, automated execution via **headless CLI / GitHub Actions CI**, automatic **visual HTML + PDF reporting**, and a local **automated self-check suite** targeting `127.0.0.1`.

> **Safety Notice:** `locust.conf` specifies `host = http://8.215.0.111` to mirror the source JMX defaults. **Do not** click **Start** in the Web UI or run `--headless` against the live target without explicit authorization and confirmed staging environment details.

## Project Structure

```text
locust-performance-test/
├── .github/workflows/performance.yml
├── reference/triv-web-stress-test.jmx
├── tests/
│   ├── check_migration.py
│   └── test_reporting.py
├── .gitignore
├── locust.conf
├── locustfile.py
├── report_builder.py
├── reporting/
│   ├── __init__.py
│   ├── analysis.py
│   ├── charts.py
│   ├── collector.py
│   ├── html_renderer.py
│   ├── integration.py
│   ├── models.py
│   ├── pdf_exporter.py
│   └── sla.py
├── requirements.txt
├── Start Locust.command
├── README.md
├── TEST_GUIDE.md
└── VALIDATION.md
```

## JMeter to Locust Mapping

| JMeter (`triv-web-stress-test.jmx`) | Locust Equivalent | Default Value |
| --- | --- | --- |
| HTTP Request Defaults (`http`, `8.215.0.111`, port `80`) | `host` (`locust.conf` / `--host`) | `http://8.215.0.111` |
| Thread Group: `users` (`10`) | `users` (`--users` / `-u`) | `10` |
| Thread Group: `ramp` (`30` seconds) | `spawn-rate` (`users / ramp_seconds`) | `0.3333333333333333` |
| Thread Group: `duration` (`60` seconds) | `run-time` (`--run-time` / `-t`) | `60s` |
| Constant Timer (`1000` ms, executed before every request) | `--think-time` (seconds, including before the first request) | `1` |
| Connect timeout (`5000` ms) | `--connect-timeout` (seconds) | `5` |
| Response timeout (`10000` ms) | `--response-timeout` (seconds) | `10` |
| HTTP Sampler `GET /` (`GET Homepage`) | `HomepageUser.homepage` | `allow_redirects=True`, `keep-alive` |
| Header Manager (`HTTP Headers`) | `self.client.headers` | `User-Agent: Apache-JMeter-Authorized-Performance-Test`, `Connection: keep-alive` |
| No Cookie Manager present | `self.client.cookies.clear()` | Cookies cleared on every iteration |

> **Spawn Rate Conversion:** JMeter's `ramp = 30` defines the total ramp-up duration in seconds, whereas Locust's `spawn-rate` defines how many users are spawned per second (`users / ramp_seconds = 10 / 30 = 0.3333333333333333`). Timers and timeouts are converted from milliseconds to seconds.

## Running via Web UI

### 1. One-Click Launcher (macOS)
Double-click **`Start Locust.command`** in Finder (or run `chmod +x "Start Locust.command" && ./"Start Locust.command"` from Terminal). The script automatically locates Python 3.11+ (preferring Python 3.12), installs `locust==2.47.0` globally if not already installed, and launches the Web UI at `http://127.0.0.1:8089`. No traffic is sent until **Start** is clicked.

### 2. Manual Global Setup (macOS / Linux / Windows)

**macOS / Linux:**
```bash
python3 -m pip install -r requirements.txt
locust
```

**Windows (PowerShell / Command Prompt):**
```powershell
python -m pip install -r requirements.txt
locust
```

Open `http://127.0.0.1:8089` in your browser. Invalid parameter values (`--think-time < 0`, timeouts `<= 0`, `NaN`, `inf`, empty values, or non-numeric strings) are rejected both at the CLI and on Web UI `POST /swarm` submissions before any load begins.

## Headless Execution, Reports & CI

### Headless CLI
```bash
python -m locust --headless --host https://your-test-environment.example \
  --users 10 --spawn-rate 0.3333333333333333 --run-time 60s \
  --think-time 1 --connect-timeout 5 --response-timeout 10 \
  --csv reports/run --html reports/run.html
```
- Generated outputs:
  - `reports/run.html` — interactive visual HTML report featuring Test Overview (separate Execution and SLA status badges), 5 KPI summary cards, an automated Executive Summary, 4 interactive SVG charts (Latency Percentile Distribution, Throughput & Failures Over Time, Response Time Trend, Concurrent Users Over Time), SLA Quality Gate table, sortable/filterable Endpoint Statistics, and Failure/Bottleneck Insights.
  - `reports/run.pdf` — print-optimized landscape PDF report rendered directly from the exact same `ReportData` source of truth via local headless Chrome/Edge/Chromium.
  - CSV files (`run_stats.csv`, `run_failures.csv`, `run_stats_history.csv`, `run_exceptions.csv`).
- Optional Quality Gate & Advanced Analysis flags:
  - `--sla-config <sla.json>` (or `LOCUST_SLA_CONFIG` / auto-detected `sla.json`): evaluate global & per-endpoint SLA thresholds (`PASSED` / `FAILED`; defaults to `NOT EVALUATED` when unconfigured). Example `sla.json`:
    ```json
    {
      "global": { "error_rate_pct": 1.0, "p95_ms": 500, "min_rps": 5.0 },
      "endpoints": { "GET Homepage": { "p95_ms": 400 } }
    }
    ```
  - `--fail-on-sla`: exit with code `1` when SLA evaluation fails.
  - `--baseline <summary.json>` & `--save-summary <summary.json>`: compare against a baseline run for regression detection.
  - `--test-env <name>`, `--test-type <label>`, `--include-system-metrics`: enrich report metadata and generator host metrics.
- In the Web UI (`http://127.0.0.1:8089`), the **Download Data** tab provides both **Download Report** (HTML) and **Download Report (PDF)** (`/stats/report/pdf`).
- Existing HTML reports can also be re-exported to PDF at any time via `python report_builder.py reports/run.html`.
- If any request failure or runtime exception occurs, Locust exits with a **nonzero exit code (`1`)**.

### GitHub Actions CI
Navigate to **Actions** -> **Performance Test** -> **Run workflow** (`workflow_dispatch`). Supply `target`, `users`, `spawn_rate`, `duration`, `think_time`, `connect_timeout`, and `response_timeout`. The workflow runs on Python 3.12, enforces `concurrency` so two load tests never overlap, fails on nonzero exit codes, and uploads the `reports/` directory (CSV, HTML, and PDF) as a build artifact with a **7-day retention period**.

### Local Automated Self-Check
```bash
python tests/check_migration.py
python tests/test_reporting.py
```
Verifies all scenario behavior, CLI/Web UI validation, and CSV/HTML/PDF report generation against an ephemeral `127.0.0.1` dummy HTTP server without contacting the real target host. For a deep-dive explanation of every test file and internal component, see [`TEST_GUIDE.md`](TEST_GUIDE.md).

## Interpreting Test Results

- **RPS (Requests per Second):** System throughput. If user concurrency increases while RPS plateaus and latency climbs sharply, the target service has reached saturation.
- **p95 & p99 Latency (ms):** `p95` indicates that 95% of requests completed at or below that duration, while `p99` captures the slowest 1% (*tail latency*). Evaluate `Median (p50)`, `p95`, and `p99` together rather than relying solely on the arithmetic mean.
- **Failures:** Total count and percentage of HTTP `4xx`/`5xx` responses and connection/read timeouts.
- **Concurrent Users vs. Users per Hour:** `10 users` in Locust represents **10 concurrent virtual users** active simultaneously, not 10 total visitors per hour. By Little's Law, 10 concurrent users with a `1.0s` think time and `0.25s` average response time (`1.25s` cycle time) generate `8 RPS`, or **28,800 requests per hour**.

## Limitations

1. **No Client-Side JavaScript Rendering:** Like the source JMeter test plan, Locust exercises HTTP transport (`GET /`) directly without executing browser JavaScript or downloading embedded page assets (CSS, JS, images).
2. **No HTML Body Content Assertions:** Requests are marked successful based on network completion within configured timeouts and non-error HTTP status codes (`2xx`/`3xx`), without inspecting HTML body content.
3. **PDF Export Browser Requirement:** Automatic HTML-to-PDF rendering requires a local Chromium-based browser (`Chrome`, `Edge`, or `Chromium`, or `LOCUST_PDF_BROWSER`). In minimal environments without one, HTML and CSV reports are still generated while PDF export is skipped with a warning.
