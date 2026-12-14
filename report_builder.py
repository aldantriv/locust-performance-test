"""Interactive HTML report builder and headless Chromium HTML-to-PDF converter for Locust."""

from __future__ import annotations

import html
import io
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from itertools import chain
from pathlib import Path

from flask import make_response, send_file
import locust.html
import locust.main
import locust.stats as locust_stats
import locust.web
from locust.util.date import format_duration, format_safe_timestamp, format_utc_timestamp

logger = logging.getLogger(__name__)

PERCENTILES = [0.50, 0.60, 0.70, 0.80, 0.90, 0.95, 0.99, 1.00]


def find_chromium_binary() -> str | None:
    """Locate an installed Chrome, Edge, or Chromium binary across Windows, macOS, and Linux."""
    custom = os.environ.get("LOCUST_PDF_BROWSER")
    if custom and Path(custom).is_file():
        return custom

    for cmd in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "microsoft-edge",
        "microsoft-edge-stable",
        "msedge",
        "chrome",
    ):
        found = shutil.which(cmd)
        if found:
            return found

    os_paths = [
        # Windows
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        # macOS
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    for candidate in os_paths:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def convert_html_to_pdf(html_path: Path, pdf_path: Path | None = None) -> Path:
    """Render an HTML report file into a PDF document using headless Chromium/Edge."""
    src = Path(html_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"HTML report file not found: {src}")

    dst = Path(pdf_path).resolve() if pdf_path else src.with_suffix(".pdf")
    dst.parent.mkdir(parents=True, exist_ok=True)

    browser = find_chromium_binary()
    if not browser:
        raise RuntimeError(
            "No Chromium/Chrome/Edge browser found for HTML-to-PDF conversion. "
            "Set LOCUST_PDF_BROWSER to the browser executable path."
        )

    with tempfile.TemporaryDirectory(prefix="locust_pdf_profile_") as profile_dir:
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={profile_dir}",
            "--no-pdf-header-footer",
            f"--print-to-pdf={dst}",
            src.as_uri(),
        ]
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45, check=False)
        if not dst.is_file() or dst.stat().st_size == 0:
            raise RuntimeError(f"PDF generation failed (exit {res.returncode}): {res.stderr.strip()}")

    return dst


def _fmt_num(val: float | int | None, digits: int = 1) -> str:
    if val is None:
        return "0"
    if isinstance(val, int) or (isinstance(val, float) and digits == 0):
        return f"{int(round(val)):,}"
    return f"{float(val):,.{digits}f}"


def _fmt_bytes(num_bytes: float) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{int(round(num_bytes))} B"


def _short_time(ts: str) -> str:
    if "T" in ts:
        return ts.split("T", 1)[1].rstrip("Z")[:8]
    return ts[-8:]


def _svg_percentile_bars(total_entry) -> str:
    labels = ["p50", "p60", "p70", "p80", "p90", "p95", "p99", "Max"]
    values = [float(total_entry.get_response_time_percentile(p) or 0) for p in PERCENTILES]
    colors = ["#10b981", "#14b8a6", "#06b6d4", "#0ea5e9", "#3b82f6", "#6366f1", "#f59e0b", "#ef4444"]
    max_val = max(max(values), 1.0)

    width, row_h, pad_top = 520, 27, 8
    height = pad_top + len(labels) * row_h + 8
    bar_x, bar_max_w = 50, 350

    rows_svg = []
    for idx, (lbl, val, color) in enumerate(zip(labels, values, colors)):
        y = pad_top + idx * row_h
        w = max(4.0, (val / max_val) * bar_max_w) if val > 0 else 3.0
        rows_svg.append(
            f"<g>"
            f'<text x="42" y="{y + 17}" text-anchor="end" fill="#475569" font-size="12" font-weight="600">{lbl}</text>'
            f'<rect x="{bar_x}" y="{y + 4}" width="{bar_max_w}" height="18" rx="6" fill="#f1f5f9"/>'
            f'<rect x="{bar_x}" y="{y + 4}" width="{w:.1f}" height="18" rx="6" fill="{color}">'
            f"<title>{lbl}: {_fmt_num(val, 0)} ms</title></rect>"
            f'<text x="{bar_x + w + 8:.1f}" y="{y + 17}" fill="#0f172a" font-size="12" font-weight="700">'
            f"{_fmt_num(val, 0)} ms</text>"
            f"</g>"
        )
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Response time percentile distribution">'
        f'{"".join(rows_svg)}</svg>'
    )


def _svg_line_chart(
    times: list[str],
    series_a: list[float],
    series_b: list[float],
    *,
    label_a: str,
    label_b: str,
    color_a: str,
    color_b: str,
    unit: str,
    grad_id: str,
) -> str:
    width, height = 520, 240
    left, right, top, bottom = 52, 18, 28, 34
    plot_w, plot_h = width - left - right, height - top - bottom

    n = len(series_a)
    max_y = max(max(series_a, default=0.0), max(series_b, default=0.0), 1.0) * 1.12

    def pt_x(i: int) -> float:
        return left + (i / max(n - 1, 1)) * plot_w

    def pt_y(v: float) -> float:
        return top + plot_h - (min(max(v, 0.0), max_y) / max_y) * plot_h

    grid = []
    for step in range(5):
        frac = step / 4
        y = top + plot_h - frac * plot_h
        val = frac * max_y
        digits = 1 if max_y < 20 and unit == "req/s" else 0
        grid.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" stroke="#e2e8f0" stroke-dasharray="3 3"/>'
            f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" fill="#64748b" font-size="10.5">'
            f"{_fmt_num(val, digits)}</text>"
        )

    pts_a = [(pt_x(i), pt_y(v)) for i, v in enumerate(series_a)]
    pts_b = [(pt_x(i), pt_y(v)) for i, v in enumerate(series_b)]

    poly_a = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts_a)
    poly_b = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts_b)
    area_a = f"{pts_a[0][0]:.1f},{top + plot_h:.1f} {poly_a} {pts_a[-1][0]:.1f},{top + plot_h:.1f}"

    dots_a = "".join(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{color_a}">'
        f"<title>{times[i]} — {label_a}: {_fmt_num(series_a[i], 2)} {unit}</title></circle>"
        for i, (x, y) in enumerate(pts_a)
        if n <= 30 or i % max(n // 20, 1) == 0 or i == n - 1
    )

    x_labels = []
    if times:
        idxs = sorted({0, (n - 1) // 2, n - 1})
        for idx in idxs:
            anchor = "start" if idx == 0 else ("end" if idx == n - 1 else "middle")
            x_labels.append(
                f'<text x="{pt_x(idx):.1f}" y="{height - 10}" text-anchor="{anchor}" fill="#64748b" font-size="10.5">'
                f"{html.escape(times[idx])}</text>"
            )

    legend = (
        f'<g transform="translate({left}, 14)">'
        f'<rect x="0" y="-8" width="12" height="4" rx="2" fill="{color_a}"/>'
        f'<text x="17" y="-3" fill="#334155" font-size="11" font-weight="600">{html.escape(label_a)}</text>'
        f'<rect x="145" y="-8" width="12" height="4" rx="2" fill="{color_b}"/>'
        f'<text x="162" y="-3" fill="#334155" font-size="11" font-weight="600">{html.escape(label_b)}</text>'
        f'<text x="{plot_w}" y="-3" text-anchor="end" fill="#64748b" font-size="10.5">Unit: {html.escape(unit)}</text>'
        f"</g>"
    )

    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(label_a)} vs {html.escape(label_b)}">'
        f'<defs><linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{color_a}" stop-opacity="0.28"/>'
        f'<stop offset="100%" stop-color="{color_a}" stop-opacity="0.02"/>'
        f"</linearGradient></defs>"
        f'{legend}{"".join(grid)}'
        f'<polygon points="{area_a}" fill="url(#{grad_id})"/>'
        f'<polyline points="{poly_a}" fill="none" stroke="{color_a}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<polyline points="{poly_b}" fill="none" stroke="{color_b}" stroke-width="2" stroke-dasharray="5 3" stroke-linecap="round"/>'
        f'{dots_a}{"".join(x_labels)}</svg>'
    )


def build_html_report(environment, show_download_link: bool = True, theme: str = "") -> str:
    """Build a visual, easy-to-read, print-ready HTML performance report."""
    del theme  # Always render a high-contrast light report optimized for readability and PDF export.
    runner = environment.runner
    req_stats = runner.stats
    total = req_stats.total
    opts = environment.parsed_options

    start_str = format_utc_timestamp(req_stats.start_time)
    end_ts = req_stats.last_request_timestamp or req_stats.start_time
    end_str = format_utc_timestamp(end_ts)
    duration_str = format_duration(req_stats.start_time, end_ts)

    if req_stats.history and req_stats.history[-1]["time"] < end_str:
        locust_stats.update_stats_history(runner, end_str)

    host = environment.host or "(target host not set)"
    num_reqs = int(total.num_requests)
    num_fails = int(total.num_failures)
    fail_pct = (num_fails / num_reqs * 100.0) if num_reqs > 0 else 0.0
    success_pct = (100.0 - fail_pct) if num_reqs > 0 else 0.0

    p50 = float(total.get_response_time_percentile(0.50) or 0)
    p95 = float(total.get_response_time_percentile(0.95) or 0)
    p99 = float(total.get_response_time_percentile(0.99) or 0)

    if num_reqs == 0:
        badge_cls, badge_txt = "status-warn", "NO TRAFFIC RECORDED"
    elif num_fails == 0:
        badge_cls, badge_txt = "status-pass", "PASSED · 0% ERRORS"
    elif fail_pct < 5.0:
        badge_cls, badge_txt = "status-warn", f"WARNING · {fail_pct:.1f}% ERRORS"
    else:
        badge_cls, badge_txt = "status-fail", f"FAILED · {fail_pct:.1f}% ERRORS"

    history = list(req_stats.history)
    if len(history) >= 2:
        times = [_short_time(str(h.get("time", ""))) for h in history]
        rps_series = [float(h.get("current_rps", [0, 0])[1] or 0) for h in history]
        fail_series = [float(h.get("current_fail_per_sec", [0, 0])[1] or 0) for h in history]
        p50_series = [float(h.get("response_time_percentile_0.5", [0, 0])[1] or 0) for h in history]
        p95_series = [float(h.get("response_time_percentile_0.95", [0, 0])[1] or 0) for h in history]
    else:
        times = [_short_time(start_str), _short_time(end_str)]
        rps_series = [float(total.total_rps), float(total.total_rps)]
        fail_series = [float(total.total_fail_per_sec), float(total.total_fail_per_sec)]
        p50_series = [p50, p50]
        p95_series = [p95, p95]

    peak_rps = max(max(rps_series, default=0.0), float(total.total_rps))

    cfg_users = getattr(opts, "num_users", None) or runner.user_count or "-"
    cfg_spawn = getattr(opts, "spawn_rate", None)
    cfg_spawn_str = f"{float(cfg_spawn):.4g}/s" if cfg_spawn else "-"
    cfg_think = getattr(opts, "think_time", 1.0)
    cfg_ct = getattr(opts, "connect_timeout", 5.0)
    cfg_rt = getattr(opts, "response_timeout", 10.0)

    takeaways = [
        f"A total of <strong>{_fmt_num(num_reqs, 0)} requests</strong> were executed against "
        f"<code>{html.escape(str(host))}</code> over <strong>{html.escape(duration_str)}</strong> "
        f"with a <strong>{success_pct:.1f}%</strong> success rate ({_fmt_num(num_fails, 0)} failed).",
        f"Average throughput reached <strong>{_fmt_num(total.total_rps, 2)} req/s</strong> "
        f"(peak <strong>{_fmt_num(peak_rps, 2)} req/s</strong>), with a median response time of "
        f"<strong>{_fmt_num(p50, 0)} ms</strong> and an average of <strong>{_fmt_num(total.avg_response_time, 1)} ms</strong>.",
        f"95% of requests completed within <strong>&le; {_fmt_num(p95, 0)} ms (p95)</strong> and 99% within "
        f"<strong>&le; {_fmt_num(p99, 0)} ms (p99)</strong> (ranging from {_fmt_num(total.min_response_time or 0, 0)} ms min "
        f"to {_fmt_num(total.max_response_time, 0)} ms max).",
    ]

    entries = list(chain(locust_stats.sort_stats(req_stats.entries), [total]))
    req_rows_html = []
    pct_rows_html = []
    for entry in entries:
        is_agg = entry is total
        row_cls = ' class="agg-row"' if is_agg else ""
        method_badge = (
            '<span class="method-pill agg-pill">TOTAL</span>'
            if is_agg
            else f'<span class="method-pill">{html.escape(entry.method or "REQ")}</span>'
        )
        e_reqs = int(entry.num_requests)
        e_fails = int(entry.num_failures)
        e_ok_pct = ((e_reqs - e_fails) / e_reqs * 100.0) if e_reqs > 0 else 0.0
        ok_cls = "pill-ok" if e_fails == 0 and e_reqs > 0 else ("pill-bad" if e_fails > 0 else "pill-neutral")

        req_rows_html.append(
            f"<tr{row_cls}>"
            f"<td>{method_badge}</td>"
            f'<th scope="row">{html.escape(entry.name)}</th>'
            f'<td class="num">{_fmt_num(e_reqs, 0)}</td>'
            f'<td class="num">{_fmt_num(e_fails, 0)}</td>'
            f'<td class="num"><span class="rate-pill {ok_cls}">{e_ok_pct:.1f}%</span></td>'
            f'<td class="num">{_fmt_num(entry.median_response_time, 0)}</td>'
            f'<td class="num">{_fmt_num(entry.avg_response_time, 1)}</td>'
            f'<td class="num">{_fmt_num(entry.min_response_time or 0, 0)}</td>'
            f'<td class="num">{_fmt_num(entry.max_response_time, 0)}</td>'
            f'<td class="num">{_fmt_num(entry.get_response_time_percentile(0.95) or 0, 0)}</td>'
            f'<td class="num">{_fmt_num(entry.get_response_time_percentile(0.99) or 0, 0)}</td>'
            f'<td class="num">{_fmt_bytes(entry.avg_content_length)}</td>'
            f'<td class="num">{_fmt_num(entry.total_rps, 2)}</td>'
            f"</tr>"
        )

        pct_cells = "".join(
            f'<td class="num">{_fmt_num(entry.get_response_time_percentile(p) or 0, 0)}</td>' for p in PERCENTILES
        )
        pct_rows_html.append(
            f'<tr{row_cls}><td>{method_badge}</td><th scope="row">{html.escape(entry.name)}</th>'
            f'{pct_cells}<td class="num">{_fmt_num(e_reqs, 0)}</td></tr>'
        )

    errors = locust_stats.sort_stats(req_stats.errors)
    exceptions = list(runner.exceptions.values())
    if errors or exceptions:
        err_rows = [
            f"<tr>"
            f'<td><span class="method-pill">{html.escape(err.method or "ERR")}</span></td>'
            f'<th scope="row">{html.escape(err.name)}</th>'
            f'<td class="err-msg">{html.escape(str(err.parse_error(err.error)))}</td>'
            f'<td class="num">{_fmt_num(err.occurrences, 0)}</td>'
            f"</tr>"
            for err in errors
        ]
        for exc in exceptions:
            err_rows.append(
                f"<tr>"
                f'<td><span class="method-pill">EXC</span></td>'
                f'<th scope="row">Python Exception</th>'
                f'<td class="err-msg">{html.escape(str(exc.get("msg", "")))}</td>'
                f'<td class="num">{_fmt_num(int(exc.get("count", 0)), 0)}</td>'
                f"</tr>"
            )
        failures_section = (
            '<div tabindex="0" role="region" aria-labelledby="cap-failures" class="table-wrapper">'
            '<table><caption id="cap-failures" class="sr-only">Recorded failures and runtime exceptions</caption>'
            '<thead><tr><th>Type</th><th>Endpoint</th><th>Error Message</th><th class="num">Occurrences</th></tr></thead>'
            f'<tbody>{"".join(err_rows)}</tbody></table></div>'
        )
    else:
        failures_section = (
            '<div class="empty-ok">'
            "<strong>No errors or exceptions recorded.</strong> All requests completed successfully without HTTP errors or network timeouts."
            "</div>"
        )

    if show_download_link:
        actions_html = (
            '<div class="actions no-print">'
            '<a class="btn btn-outline" href="/stats/report?download=1">Download HTML</a>'
            '<a class="btn btn-primary" href="/stats/report/pdf">Download PDF</a>'
            '<button class="btn btn-ghost" type="button" onclick="window.print()">Print</button>'
            "</div>"
        )
    else:
        actions_html = (
            '<div class="actions no-print">'
            '<button class="btn btn-primary" type="button" onclick="window.print()">Print / Save PDF</button>'
            "</div>"
        )

    chart_pct = _svg_percentile_bars(total)
    chart_rps = _svg_line_chart(
        times,
        rps_series,
        fail_series,
        label_a="Throughput (RPS)",
        label_b="Failures/s",
        color_a="#0ea5e9",
        color_b="#ef4444",
        unit="req/s",
        grad_id="gradRps",
    )
    chart_lat = _svg_line_chart(
        times,
        p50_series,
        p95_series,
        label_a="Median (p50)",
        label_b="Tail (p95)",
        color_a="#10b981",
        color_b="#6366f1",
        unit="ms",
        grad_id="gradLat",
    )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Locust Performance Report — {html.escape(str(host))}</title>
  <style>
    :root {{
      --bg: #f8fafc;
      --card: #ffffff;
      --ink: #0f172a;
      --muted: #64748b;
      --line: #e2e8f0;
      --brand: #0284c7;
      --ok: #059669;
      --ok-bg: #ecfdf5;
      --warn: #d97706;
      --warn-bg: #fffbeb;
      --fail: #dc2626;
      --fail-bg: #fef2f2;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.5;
      -webkit-print-color-adjust: exact;
      print-color-adjust: exact;
    }}
    h1, h2, h3 {{ margin: 0; text-wrap: balance; }}
    p, li {{ text-wrap: pretty; }}
    svg {{ display: block; inline-size: 100%; block-size: auto; }}
    .container {{ max-inline-size: 1240px; margin-inline: auto; padding: 24px 20px 40px; }}
    .hero {{
      background: linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #0c4a6e 100%);
      color: #f8fafc;
      border-radius: 16px;
      padding: 24px 28px;
      display: flex;
      flex-wrap: wrap;
      gap: 16px;
      align-items: safe center;
      justify-content: space-between;
      box-shadow: 0 10px 25px -10px rgba(15, 23, 42, 0.35);
    }}
    .hero-title {{ display: flex; flex-direction: column; gap: 6px; min-inline-size: 0; }}
    .eyebrow {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.08em; color: #7dd3fc; font-weight: 700; }}
    .hero h1 {{ font-size: clamp(1.3rem, 2.4vw, 1.75rem); font-weight: 800; }}
    .hero-meta {{ display: flex; flex-wrap: wrap; gap: 8px; margin-block-start: 6px; }}
    .meta-chip {{
      background: rgba(255, 255, 255, 0.1);
      border: 1px solid rgba(255, 255, 255, 0.16);
      border-radius: 999px;
      padding: 3px 11px;
      font-size: 12px;
      color: #e2e8f0;
    }}
    .hero-right {{ display: flex; flex-direction: column; align-items: flex-end; gap: 10px; }}
    .status-badge {{
      padding: 6px 14px;
      border-radius: 999px;
      font-size: 12.5px;
      font-weight: 800;
      letter-spacing: 0.03em;
    }}
    .status-pass {{ background: #10b981; color: #022c22; }}
    .status-warn {{ background: #fbbf24; color: #451a03; }}
    .status-fail {{ background: #f87171; color: #450a0a; }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    .btn {{
      display: inline-flex;
      align-items: center;
      padding: 7px 14px;
      border-radius: 8px;
      font-size: 13px;
      font-weight: 600;
      text-decoration: none;
      cursor: pointer;
      border: 1px solid transparent;
    }}
    .btn-primary {{ background: #38bdf8; color: #082f49; }}
    .btn-outline {{ background: rgba(255, 255, 255, 0.12); color: #f8fafc; border-color: rgba(255, 255, 255, 0.25); }}
    .btn-ghost {{ background: transparent; color: #cbd5e1; border-color: rgba(255, 255, 255, 0.18); }}

    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
      gap: 14px;
      margin-block-start: 18px;
    }}
    .kpi-card {{
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 16px 18px;
      position: relative;
      overflow: clip;
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
      break-inside: avoid;
    }}
    .kpi-card::before {{
      content: "";
      position: absolute;
      inset-block-start: 0;
      inset-inline: 0;
      block-size: 4px;
      background: var(--accent, var(--brand));
    }}
    .kpi-label {{ font-size: 12px; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
    .kpi-value {{ font-size: 1.65rem; font-weight: 800; margin-block: 4px 2px; font-variant-numeric: tabular-nums; }}
    .kpi-sub {{ font-size: 12.5px; color: var(--muted); font-variant-numeric: tabular-nums; }}
    .progress-track {{ block-size: 6px; background: #e2e8f0; border-radius: 999px; margin-block-start: 8px; overflow: clip; }}
    .progress-bar {{ block-size: 100%; border-radius: 999px; background: linear-gradient(90deg, #10b981, #0ea5e9); }}

    .takeaway {{
      margin-block-start: 16px;
      background: #f0f9ff;
      border: 1px solid #bae6fd;
      border-inline-start: 5px solid #0284c7;
      border-radius: 12px;
      padding: 14px 18px;
      break-inside: avoid;
    }}
    .takeaway h2 {{ font-size: 14px; color: #0369a1; margin-block-end: 6px; }}
    .takeaway ul {{ margin: 0; padding-inline-start: 18px; font-size: 13.5px; color: #0f172a; }}
    .takeaway li + li {{ margin-block-start: 4px; }}
    .takeaway code {{ background: #e0f2fe; padding: 1px 6px; border-radius: 5px; font-size: 12.5px; }}

    .charts-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
      gap: 14px;
      margin-block-start: 18px;
    }}
    .panel {{
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 18px 20px;
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
      break-inside: avoid;
    }}
    .panel-section {{ margin-block-start: 18px; }}
    .panel-head {{ display: flex; justify-content: space-between; align-items: baseline; margin-block-end: 12px; gap: 8px; }}
    .panel-head h2 {{ font-size: 15.5px; font-weight: 700; }}
    .panel-hint {{ font-size: 12px; color: var(--muted); }}

    .table-wrapper {{
      overflow: auto;
      max-inline-size: 100%;
      border: 1px solid var(--line);
      border-radius: 10px;
    }}
    table {{
      inline-size: 100%;
      border-collapse: separate;
      border-spacing: 0;
      font-size: 13px;
      font-variant-numeric: tabular-nums;
    }}
    thead th {{
      position: sticky;
      inset-block-start: 0;
      background: #f1f5f9;
      color: #334155;
      font-weight: 700;
      text-align: left;
      padding: 10px 12px;
      border-block-end: 1px solid var(--line);
      white-space: nowrap;
    }}
    tbody td, tbody th {{
      padding: 10px 12px;
      border-block-end: 1px solid #f1f5f9;
      text-align: left;
      font-weight: 500;
    }}
    tbody tr:nth-child(even) {{ background: #fafcff; }}
    tbody tr.agg-row {{ background: #f0f9ff; font-weight: 700; }}
    tbody tr.agg-row th, tbody tr.agg-row td {{ font-weight: 700; border-block-start: 2px solid #bae6fd; border-block-end: none; }}
    .num {{ text-align: right !important; white-space: nowrap; }}
    .method-pill {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 6px;
      font-size: 11px;
      font-weight: 700;
      background: #e0f2fe;
      color: #0369a1;
    }}
    .agg-pill {{ background: #0284c7; color: #ffffff; }}
    .rate-pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11.5px; font-weight: 700; }}
    .pill-ok {{ background: var(--ok-bg); color: var(--ok); }}
    .pill-bad {{ background: var(--fail-bg); color: var(--fail); }}
    .pill-neutral {{ background: #f1f5f9; color: #475569; }}
    .err-msg {{ color: #b91c1c; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12px; word-break: break-word; }}
    .empty-ok {{
      background: var(--ok-bg);
      border: 1px solid #a7f3d0;
      color: #065f46;
      padding: 13px 16px;
      border-radius: 10px;
      font-size: 13.5px;
    }}
    .footer {{ margin-block-start: 20px; text-align: center; font-size: 12px; color: var(--muted); }}
    .sr-only {{ position: absolute; inline-size: 1px; block-size: 1px; overflow: clip; clip-path: inset(50%); white-space: nowrap; }}

    @page {{ size: A4 landscape; margin: 8mm 10mm; }}
    @media print {{
      body {{ background: #ffffff; font-size: 12px; }}
      .container {{ max-inline-size: none; padding: 0; }}
      .no-print {{ display: none !important; }}
      .hero {{ padding: 14px 20px; border-radius: 12px; box-shadow: none; }}
      .hero h1 {{ font-size: 1.35rem; }}
      .kpi-grid {{ margin-block-start: 10px; gap: 10px; }}
      .kpi-card {{ padding: 11px 14px; border-radius: 10px; box-shadow: none; }}
      .kpi-value {{ font-size: 1.35rem; }}
      .takeaway {{ margin-block-start: 10px; padding: 10px 14px; border-radius: 10px; }}
      .takeaway ul {{ font-size: 12px; }}
      .charts-grid {{ margin-block-start: 10px; gap: 10px; grid-template-columns: repeat(3, 1fr); }}
      .panel {{ padding: 12px 14px; border-radius: 10px; box-shadow: none; }}
      .panel-section {{ margin-block-start: 10px; }}
      .panel-head {{ margin-block-end: 8px; }}
      .panel-head h2 {{ font-size: 13.5px; }}
      table {{ font-size: 11.5px; }}
      thead th, tbody td, tbody th {{ padding: 7px 9px; }}
      .table-wrapper {{ overflow: visible; }}
      thead th {{ position: static; }}
      .footer {{ margin-block-start: 10px; }}
    }}
  </style>
</head>
<body>
  <main class="container">
    <header class="hero">
      <div class="hero-title">
        <span class="eyebrow">Locust Load &amp; Stress Test Report</span>
        <h1>Target: {html.escape(str(host))}</h1>
        <div class="hero-meta">
          <span class="meta-chip">Started: {html.escape(start_str)}</span>
          <span class="meta-chip">Completed: {html.escape(end_str)}</span>
          <span class="meta-chip">Duration: {html.escape(duration_str)}</span>
          <span class="meta-chip">Users: {html.escape(str(cfg_users))}</span>
          <span class="meta-chip">Spawn Rate: {html.escape(cfg_spawn_str)}</span>
          <span class="meta-chip">Think Time: {cfg_think:g}s</span>
          <span class="meta-chip">Timeouts: {cfg_ct:g}s / {cfg_rt:g}s</span>
        </div>
      </div>
      <div class="hero-right">
        <span class="status-badge {badge_cls}">{html.escape(badge_txt)}</span>
        {actions_html}
      </div>
    </header>

    <section class="kpi-grid" aria-label="Key performance indicators">
      <article class="kpi-card" style="--accent: #0ea5e9">
        <div class="kpi-label">Total Requests</div>
        <div class="kpi-value">{_fmt_num(num_reqs, 0)}</div>
        <div class="kpi-sub">Success rate: <strong>{success_pct:.1f}%</strong></div>
        <div class="progress-track"><div class="progress-bar" style="width: {success_pct:.1f}%"></div></div>
      </article>
      <article class="kpi-card" style="--accent: #10b981">
        <div class="kpi-label">Throughput (RPS)</div>
        <div class="kpi-value">{_fmt_num(total.total_rps, 2)} <small style="font-size:0.85rem;font-weight:600">req/s</small></div>
        <div class="kpi-sub">Peak: {_fmt_num(peak_rps, 2)} req/s</div>
      </article>
      <article class="kpi-card" style="--accent: #6366f1">
        <div class="kpi-label">Median Latency (p50)</div>
        <div class="kpi-value">{_fmt_num(p50, 0)} <small style="font-size:0.85rem;font-weight:600">ms</small></div>
        <div class="kpi-sub">Average: {_fmt_num(total.avg_response_time, 1)} ms</div>
      </article>
      <article class="kpi-card" style="--accent: #f59e0b">
        <div class="kpi-label">Tail Latency (p95 / p99)</div>
        <div class="kpi-value">{_fmt_num(p95, 0)} <small style="font-size:0.85rem;font-weight:600">ms</small></div>
        <div class="kpi-sub">p99: {_fmt_num(p99, 0)} ms · Max: {_fmt_num(total.max_response_time, 0)} ms</div>
      </article>
      <article class="kpi-card" style="--accent: {'#10b981' if num_fails == 0 else '#ef4444'}">
        <div class="kpi-label">Total Failures</div>
        <div class="kpi-value" style="color: {'#059669' if num_fails == 0 else '#dc2626'}">{_fmt_num(num_fails, 0)}</div>
        <div class="kpi-sub">Failure rate: {fail_pct:.2f}% ({_fmt_num(total.total_fail_per_sec, 2)}/s)</div>
      </article>
    </section>

    <section class="takeaway" aria-label="Executive summary">
      <h2>Executive Summary</h2>
      <ul>
        {"".join(f"<li>{item}</li>" for item in takeaways)}
      </ul>
    </section>

    <section class="charts-grid" aria-label="Performance charts">
      <article class="panel">
        <div class="panel-head">
          <h2>Latency Percentile Distribution</h2>
          <span class="panel-hint">Shorter bars indicate faster responses</span>
        </div>
        {chart_pct}
      </article>
      <article class="panel">
        <div class="panel-head">
          <h2>Throughput &amp; Failures Over Time</h2>
          <span class="panel-hint">RPS vs Failures/s</span>
        </div>
        {chart_rps}
      </article>
      <article class="panel">
        <div class="panel-head">
          <h2>Response Time Trend</h2>
          <span class="panel-hint">Median (p50) vs Tail (p95)</span>
        </div>
        {chart_lat}
      </article>
    </section>

    <section class="panel panel-section">
      <div class="panel-head">
        <h2>Request Statistics by Endpoint</h2>
        <span class="panel-hint">Response times in milliseconds (ms)</span>
      </div>
      <div tabindex="0" role="region" aria-labelledby="cap-requests" class="table-wrapper">
        <table>
          <caption id="cap-requests" class="sr-only">Request statistics by endpoint</caption>
          <thead>
            <tr>
              <th>Method</th>
              <th>Endpoint</th>
              <th class="num">Requests</th>
              <th class="num">Failures</th>
              <th class="num">Success</th>
              <th class="num">Median</th>
              <th class="num">Avg</th>
              <th class="num">Min</th>
              <th class="num">Max</th>
              <th class="num">p95</th>
              <th class="num">p99</th>
              <th class="num">Avg Size</th>
              <th class="num">RPS</th>
            </tr>
          </thead>
          <tbody>
            {"".join(req_rows_html)}
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel panel-section">
      <div class="panel-head">
        <h2>Response Time Percentiles (ms)</h2>
        <span class="panel-hint">p50 through p100 (Max)</span>
      </div>
      <div tabindex="0" role="region" aria-labelledby="cap-pct" class="table-wrapper">
        <table>
          <caption id="cap-pct" class="sr-only">Response time percentiles by endpoint</caption>
          <thead>
            <tr>
              <th>Method</th>
              <th>Endpoint</th>
              <th class="num">50%</th>
              <th class="num">60%</th>
              <th class="num">70%</th>
              <th class="num">80%</th>
              <th class="num">90%</th>
              <th class="num">95%</th>
              <th class="num">99%</th>
              <th class="num">100%</th>
              <th class="num">Requests</th>
            </tr>
          </thead>
          <tbody>
            {"".join(pct_rows_html)}
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel panel-section">
      <div class="panel-head">
        <h2>Failures &amp; Exceptions</h2>
        <span class="panel-hint">HTTP 4xx/5xx errors, timeouts, and runtime exceptions</span>
      </div>
      {failures_section}
    </section>

    <footer class="footer">
      Generated by Locust 2.47.0 · Scenario: <code>{html.escape(str(environment.locustfile or "locustfile.py"))}</code>
    </footer>
  </main>
</body>
</html>
"""


def install_reporting(events) -> None:
    """Register the custom HTML report builder and enable automatic PDF export for headless and Web UI runs."""
    # Increase timeline chart resolution from the 5-second default to 1-second intervals.
    locust_stats.HISTORY_STATS_INTERVAL_SEC = 1
    locust.html.get_html_report = build_html_report
    locust.main.get_html_report = build_html_report
    locust.web.get_html_report = build_html_report

    state = {"env": None}

    @events.init.add_listener
    def _setup_reporting(environment, **_kwargs) -> None:
        state["env"] = environment
        if not environment.web_ui:
            return

        environment.web_ui.template_args["extended_csv_files"] = [
            {"href": "./stats/report/pdf", "title": "Download Report (PDF)"},
        ]

        @environment.web_ui.app.route("/stats/report/pdf")
        @environment.web_ui.auth_required_if_enabled
        def download_pdf_report():
            html_content = build_html_report(environment, show_download_link=False)
            ts = format_safe_timestamp(environment.stats.start_time)
            host_part = f"_{environment.host}" if environment.host else ""
            safe_name = f"Locust_{ts}_{environment.locustfile}{host_part}.pdf".replace("://", "_").replace("/", "_")

            with tempfile.TemporaryDirectory(prefix="locust_web_pdf_") as tmp_dir:
                tmp_html = Path(tmp_dir) / "report.html"
                tmp_pdf = Path(tmp_dir) / "report.pdf"
                tmp_html.write_text(html_content, encoding="utf-8")
                try:
                    convert_html_to_pdf(tmp_html, tmp_pdf)
                except Exception as exc:
                    logger.error("Failed to generate PDF report: %s", exc)
                    return make_response(f"Failed to generate PDF report: {exc}", 500)

                pdf_bytes = tmp_pdf.read_bytes()

            return send_file(
                path_or_file=io.BytesIO(pdf_bytes),
                mimetype="application/pdf",
                as_attachment=True,
                download_name=safe_name,
            )

    @events.quit.add_listener
    def _export_headless_pdf(**_kwargs) -> None:
        env = state["env"]
        html_opt = getattr(getattr(env, "parsed_options", None), "html_file", None)
        if not html_opt:
            return
        html_path = Path(html_opt)
        if not html_path.is_file():
            return
        try:
            pdf_path = convert_html_to_pdf(html_path)
            logger.info("PDF report saved to %s", pdf_path)
        except Exception as exc:
            logger.warning("Skipped HTML-to-PDF conversion: %s", exc)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: python report_builder.py <path/to/report.html> [path/to/output.pdf]")
        return 1
    src = Path(argv[1])
    dst = Path(argv[2]) if len(argv) >= 3 else None
    out = convert_html_to_pdf(src, dst)
    print(f"PDF report created: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
