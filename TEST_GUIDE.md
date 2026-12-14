# Detailed Guide to Test Files & Architecture

This document provides an in-depth technical explanation of every test, reporting, configuration, and automation file in the `locust-performance-test` project, detailing how each component works internally and how it maintains behavioral parity with the original Apache JMeter test plan.

---

## 1. Architecture & Component Interaction

```mermaid
flowchart LR
    JMX["reference/triv-web-stress-test.jmx<br/>(Source JMeter Baseline)"] -. "1:1 Scenario Parity" .-> LF["locustfile.py<br/>(HomepageUser + Validation)"]
    CONF["locust.conf<br/>(Default Parameters)"] --> LF
    LAUNCHER["Start Locust.command<br/>(macOS Web UI Launcher)"] --> LF
    CI[".github/workflows/performance.yml<br/>(Manual Headless CI)"] --> LF
    LF --> RB["report_builder.py<br/>(Visual HTML + Chromium PDF)"]
    RB --> OUT["reports/<br/>(CSV + HTML + PDF)"]
    CHECK["tests/check_migration.py<br/>(Automated Self-Check)"] -- "Tests CLI, Headless & Web UI" --> LF
    CHECK -- "127.0.0.1 Ephemeral Port" --> DUMMY["Local Dummy HTTP/1.1 Server"]
```

---

## 2. File-by-File Breakdown

### 2.1 `reference/triv-web-stress-test.jmx` — Source JMeter Baseline
The original Apache JMeter `5.6.3` XML test plan preserved as an immutable specification reference. Its internal tree defines the exact behavior replicated in Locust:
- **`TestPlan` (`TRIV Web Stress Test`):** Non-functional load mode (`functional_mode=false`), graceful teardown (`tearDown_on_shutdown=true`).
- **`ThreadGroup` (`HTTP Stress Thread Group`):**
  - `num_threads`: `${__P(users,10)}` (10 concurrent virtual users by default).
  - `ramp_time`: `${__P(ramp,30)}` (30 seconds total ramp-up window).
  - `scheduler=true`, `duration`: `${__P(duration,60)}` (60 seconds execution window).
  - `LoopController.loops = -1` and `on_sample_error = continue` (threads loop indefinitely until duration expires and continue running after individual sample failures).
- **`ConfigTestElement` (`HTTP Request Defaults`):** Sets target `http://8.215.0.111:80`, `connect_timeout = 5000` ms, and `response_timeout = 10000` ms.
- **`HeaderManager` (`HTTP Headers`):** Injects `User-Agent: Apache-JMeter-Authorized-Performance-Test` and `Connection: keep-alive`.
- **`HTTPSamplerProxy` (`GET Homepage`):** Issues `GET /` with `follow_redirects=true`, `auto_redirects=false`, `use_keepalive=true`, and no embedded resource parsing (`embedded_url_re` empty).
- **`ConstantTimer` (`Think Time`):** `${__P(think,1000)}` (1000 ms). Because it is placed at the `ThreadGroup` level alongside the sampler, JMeter executes this delay **before every sampler execution, including the very first request**.
- **Intentional Omissions in JMX:** No `HTTPCookieManager`, `HTTPCacheManager`, or `ResponseAssertion` elements exist, meaning cookies are never stored across requests and success is determined strictly by transport completion and HTTP status codes.

---

### 2.2 `locustfile.py` — Core Scenario & Input Validation
The primary entry point loaded by Locust for both headless and Web UI execution.

#### Key Components
1. ** Reporting Hook Initialization (`install_reporting(events)`):**
   Activates the custom visual HTML template and automatic HTML-to-PDF exporter as soon as Locust loads `locustfile.py`.
2. **`CUSTOM_PARAMS` & `parse_seconds(raw, flag_name, allow_zero)`:**
   Centralized numeric validator shared by both the CLI parser and the Web UI form interceptor:
   - Rejects `bool`, `None`, empty/whitespace strings, and non-numeric text.
   - Rejects non-finite IEEE-754 floats (`NaN`, `inf`, `-inf`, and overflow values like `1e500`) via `math.isfinite()`.
   - Enforces `value >= 0` for `--think-time` (`allow_zero=True`) and `value > 0` for `--connect-timeout` and `--response-timeout` (`allow_zero=False`).
   - Normalizes `-0.0` to `0.0`.
3. **`register_custom_args(parser)` (`@events.init_command_line_parser.add_listener`):**
   Registers `--think-time` (default `1.0`), `--connect-timeout` (default `5.0`), and `--response-timeout` (default `10.0`). Locust automatically surfaces arguments registered through this event as editable fields in the Web UI startup form.
4. **`register_web_validation(environment)` (`@events.init.add_listener`):**
   Attaches a Flask `before_request` hook on `environment.web_ui.app` targeting `POST /swarm`:
   - **Why this is required:** When a user starts a test from the Web UI, Locust casts custom form inputs directly with `float(value)` instead of invoking `argparse` validators, which would otherwise allow negative numbers, `NaN`, or crash with HTTP `500` on text/empty strings.
   - Returns HTTP `400` with `{"success": false, "message": "..."}` immediately on invalid input, keeping the runner in `ready` state with zero spawned users.
5. **`HomepageUser(HttpUser)`:**
   - `wait_time(self)`: Reads `self.environment.parsed_options.think_time` dynamically so live edits in the Web UI take effect immediately.
   - `on_start(self)`: Configures persistent session headers (`User-Agent` and `Connection: keep-alive`), clears cookies, and calls `self.wait()` **before entering the task loop**. Using `self.wait()` (rather than raw `time.sleep`) places the greenlet in `LOCUST_STATE_WAITING`, allowing instant cancellation if the test is stopped during the initial think time.
   - `@task homepage(self)`: Builds the `(connect_timeout, response_timeout)` tuple for `requests`, clears `self.client.cookies` before and inside a `finally` block after `self.client.get("/", name="GET Homepage", allow_redirects=True, timeout=timeout)` so `Set-Cookie` headers from redirects or responses never carry over to subsequent iterations.

---

### 2.3 `report_builder.py` — Visual HTML Report & HTML-to-PDF Engine
Replaces Locust's stock report template with a high-contrast, self-contained executive dashboard and converts the resulting HTML directly into a 2-page A4 landscape PDF.

#### Key Components
1. **`find_chromium_binary()` & `convert_html_to_pdf(html_path, pdf_path)`:**
   - Searches `LOCUST_PDF_BROWSER`, `PATH`, and standard OS install locations for Google Chrome, Microsoft Edge, Brave, or Chromium across Windows, macOS, and Linux.
   - Renders `html_path.as_uri()` via `--headless=new --print-to-pdf` using a temporary `--user-data-dir` profile (preventing session handoff conflicts if a browser window is already open on desktop) and `--no-sandbox` (for Linux CI containers).
   - Requires **zero additional Python dependencies**, keeping `requirements.txt` strictly pinned to `locust==2.47.0`.
2. **Offline Inline SVG Charts (`_svg_percentile_bars`, `_svg_line_chart`):**
   - Renders three vector charts directly in HTML without external JavaScript CDNs (ensuring instant offline loading and deterministic PDF rendering):
     1. **Latency Percentile Distribution:** Horizontal color-coded bars from `p50` through `p99` and `Max`.
     2. **Throughput & Failures Over Time:** Area/polyline chart comparing `RPS` against `Failures/s` at 1-second resolution (`HISTORY_STATS_INTERVAL_SEC = 1`).
     3. **Response Time Trend:** Dual-line chart comparing `Median (p50)` vs. `Tail (p95)` over time.
3. **`build_html_report(environment, show_download_link, theme)`:**
   - Computes status badges (`PASSED · 0% ERRORS`, `WARNING`, `FAILED`, or `NO TRAFFIC RECORDED`), 5 KPI cards, a plain-English **Executive Summary**, accessible endpoint/percentile tables, and failure diagnostics.
   - Includes tailored `@page { size: A4 landscape }` and `@media print` CSS rules (`print-color-adjust: exact`, `break-inside: avoid`) so Page 1 displays the complete visual dashboard and Page 2 displays the detailed statistical tables.
4. **`install_reporting(events)` & Standalone CLI (`main`):**
   - Hooks `locust.html.get_html_report`, `locust.main.get_html_report`, and `locust.web.get_html_report`.
   - Adds **Download Report (PDF)** (`/stats/report/pdf`) to the Web UI's **Download Data** tab via `extended_csv_files`.
   - Listens to `@events.quit` so any headless run using `--html reports/run.html` automatically writes `reports/run.pdf` alongside it before process exit.
   - Can also be invoked manually: `python report_builder.py reports/run.html`.

---

### 2.4 `tests/check_migration.py` — Automated Self-Check Suite
A standalone verification script built purely on the Python standard library (`http.server`, `subprocess`, `csv`, `urllib`, `socket`, `tempfile`, `threading`) that validates every functional requirement against `127.0.0.1` without ever contacting the production/staging host.

#### Internal Test Harness
- **`DummyServer` & `DummyHandler`:** Multi-threaded HTTP/1.1 local server bound to `("127.0.0.1", 0)` (OS-assigned ephemeral port). Supports four switchable modes (`"ok"`, `"302"`, `"503"`, `"timeout"`).
- **Epoch Isolation (`srv.epoch`):** Incremented on every `server.reset(mode)`. Slow in-flight threads from the read-timeout test check `srv.epoch == epoch` before sleeping further or recording requests, eliminating cross-test race conditions.

#### Five Verification Stages
| Stage | Function | What It Verifies |
| --- | --- | --- |
| **`[1/5]`** | `test_cli_validation` | Launches Locust CLI with `--think-time -1`, `--think-time nan`, `--connect-timeout 0`, and `--response-timeout abc`; asserts nonzero exit codes and `0` requests received by `DummyServer`. |
| **`[2/5]`** | `test_headless_cases` (`302`) | `GET /` returns `302 -> /home` with `Set-Cookie`. Asserts exit code `0`; non-empty CSV, HTML (`Executive Summary`), and valid PDF (`%PDF-`) files; `User-Agent` and `Connection: keep-alive` on every request; absence of `Cookie` headers on subsequent `GET /` iterations; and inter-iteration gaps matching `--think-time`. |
| **`[3/5]`** | `test_headless_cases` (`503`) | `GET /` returns `503 Service Unavailable`. Asserts nonzero exit code (`1`), failure count `>= 1` in `_stats.csv`, and generation of HTML + PDF reports. |
| **`[4/5]`** | `test_headless_cases` (`timeout`) | Server delays `1.2s` while `--response-timeout` is `0.25s`. Asserts nonzero exit code (`1`), timeout failure recorded in CSV, and generation of HTML + PDF reports. |
| **`[5/5]`** | `test_web_ui` | Starts Web UI on a free port without `--headless`; verifies `0` requests while idle; parses `window.templateArgs` to confirm `think_time`, `connect_timeout`, and `response_timeout` appear in `extra_options`; posts 7 invalid payloads to `POST /swarm` and asserts HTTP `400` + `0` requests; runs a valid `2s` test confirming initial `think_time` delay before request #1 and automatic transition to `stopped`; restarts via `POST /swarm` and stops manually via `POST /stop`; verifies HTTP `200` and valid content from `/stats/report?download=1` (HTML), `/stats/report/pdf` (`%PDF-`), `/stats/requests/csv`, `/stats/failures/csv`, and `/exceptions/csv`. |

---

### 2.5 Configuration, Launcher & CI Files

- **`locust.conf`:**
  Supplies default runtime flags read automatically by `ConfigArgParse`:
  - `locustfile = locustfile.py`
  - `host = http://8.215.0.111`
  - `users = 10`, `spawn-rate = 0.3333333333333333` (`10 users / 30s ramp`), `run-time = 60s`
  - `web-host = 127.0.0.1`, `web-port = 8089`
- **`Start Locust.command`:**
  macOS Finder double-clickable Bash script (saved with strict LF line endings). Prepends Homebrew and user paths (`/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin`), locates Python `3.11+` (prioritizing `python3.12`), installs `requirements.txt` globally whenever `locust != 2.47.0`, and runs `exec "$PYTHON_BIN" -m locust` in idle Web UI mode.
- **`.github/workflows/performance.yml`:**
  Manual `workflow_dispatch` GitHub Actions workflow accepting `target`, `users`, `spawn_rate`, `duration`, `think_time`, `connect_timeout`, and `response_timeout`. Enforces single-run `concurrency` (`cancel-in-progress: false`), sets up Python `3.12`, passes inputs safely via environment variables to headless Locust, verifies both `reports/run.html` and `reports/run.pdf` exist, and uploads `reports/` with `retention-days: 7` (`if: always()`).
- **`requirements.txt` & `.gitignore`:**
  Pins `locust==2.47.0` for reproducible builds and excludes `.venv/`, `__pycache__/`, `.pytest_cache/`, `reports/`, `*.log`, `.DS_Store`, and `._*` from version control.
