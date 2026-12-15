"""Modern, accessible HTML renderer for Locust performance reports (single source of truth for Web UI and PDF)."""

from __future__ import annotations

import html

from .charts import render_all_charts
from .models import EndpointStats, ReportData


def _fmt_num(val: float | int | None, digits: int = 1) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, int) or digits == 0:
        return f"{int(round(val)):,}"
    return f"{float(val):,.{digits}f}"


def _fmt_ms(val: float | None, digits: int = 0) -> str:
    if val is None:
        return "N/A"
    return _fmt_num(val, digits)


def _fmt_bytes(num_bytes: float) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{int(round(num_bytes))} B"


def _exec_badge_class(status: str) -> str:
    if status == "COMPLETED":
        return "badge-pass"
    if status in ("INTERRUPTED", "NO TRAFFIC"):
        return "badge-warn"
    return "badge-fail"


def _sla_badge_class(status: str) -> str:
    if status == "PASSED":
        return "badge-pass"
    if status == "FAILED":
        return "badge-fail"
    return "badge-neutral"


def _sla_pill(status: str) -> str:
    if status == "PASSED":
        return '<span class="rate-pill pill-ok">PASSED</span>'
    if status == "FAILED":
        return '<span class="rate-pill pill-bad">FAILED</span>'
    return '<span class="rate-pill pill-neutral">NOT EVALUATED</span>'


def _render_endpoint_row(ep: EndpointStats, is_agg: bool = False) -> str:
    row_cls = ' class="agg-row"' if is_agg else ""
    method_badge = (
        '<span class="method-pill agg-pill">TOTAL</span>'
        if is_agg
        else f'<span class="method-pill">{html.escape(ep.method)}</span>'
    )
    err_cls = "pill-ok" if ep.failures == 0 and ep.requests > 0 else ("pill-bad" if ep.failures > 0 else "pill-neutral")
    data_attrs = (
        ""
        if is_agg
        else f' data-name="{html.escape((ep.method + " " + ep.name).lower())}" '
        f'data-has-fail="{"1" if ep.failures > 0 else "0"}" '
        f'data-sla="{html.escape(ep.sla_status)}"'
    )

    def td_num(val: float | int | None, digits: int = 0) -> str:
        raw = "" if val is None else str(float(val))
        return f'<td class="num" data-value="{raw}">{_fmt_num(val, digits)}</td>'

    return (
        f"<tr{row_cls}{data_attrs}>"
        f'<td data-value="{html.escape(ep.method)}">{method_badge}</td>'
        f'<th scope="row" data-value="{html.escape(ep.name.lower())}">{html.escape(ep.name)}</th>'
        f"{td_num(ep.requests, 0)}"
        f"{td_num(ep.failures, 0)}"
        f'<td class="num" data-value="{ep.error_rate_pct:.4f}"><span class="rate-pill {err_cls}">{ep.error_rate_pct:.2f}%</span></td>'
        f"{td_num(ep.median_ms, 0)}"
        f"{td_num(ep.avg_ms, 1)}"
        f"{td_num(ep.min_ms, 0)}"
        f"{td_num(ep.actual_max_ms, 0)}"
        f"{td_num(ep.p95_ms, 0)}"
        f"{td_num(ep.p99_ms, 0)}"
        f'<td class="num" data-value="{ep.rps:.4f}">{_fmt_num(ep.rps, 2)}</td>'
        f'<td class="num" data-value="{html.escape(ep.sla_status)}">{_sla_pill(ep.sla_status)}</td>'
        f"</tr>"
    )


def _render_percentile_row(ep: EndpointStats, is_agg: bool = False) -> str:
    row_cls = ' class="agg-row"' if is_agg else ""
    method_badge = (
        '<span class="method-pill agg-pill">TOTAL</span>'
        if is_agg
        else f'<span class="method-pill">{html.escape(ep.method)}</span>'
    )
    keys = ("p50", "p60", "p70", "p80", "p90", "p95", "p99", "max")
    cells = "".join(f'<td class="num">{_fmt_ms(ep.percentiles.get(k), 0)}</td>' for k in keys)
    return (
        f'<tr{row_cls}><td>{method_badge}</td><th scope="row">{html.escape(ep.name)}</th>'
        f'{cells}<td class="num">{_fmt_bytes(ep.avg_bytes)}</td><td class="num">{_fmt_num(ep.requests, 0)}</td></tr>'
    )


def _render_sla_section(data: ReportData) -> str:
    sla = data.sla
    badge = f'<span class="inline-badge {_sla_badge_class(sla.status)}">SLA: {html.escape(sla.status)}</span>'
    if not sla.checks:
        return (
            f'<section class="panel panel-section" aria-label="Performance Quality Gate">'
            f'<div class="panel-head"><h2>Performance Quality Gate (SLA / SLO)</h2>{badge}</div>'
            f'<div class="empty-neutral">'
            f"<strong>NOT EVALUATED.</strong> No SLA thresholds were configured. "
            f"Provide <code>--sla-config sla.json</code> (or set <code>LOCUST_SLA_CONFIG</code>) to enable automated quality gate checks."
            f"</div></section>"
        )

    rows = "".join(
        f"<tr>"
        f"<td><strong>{html.escape(c.scope)}</strong></td>"
        f"<td>{html.escape(c.metric)}</td>"
        f'<td class="num">{html.escape(c.threshold)}</td>'
        f'<td class="num">{html.escape(c.actual)}</td>'
        f'<td class="num">{_sla_pill(c.status)}</td>'
        f"</tr>"
        for c in sla.checks
    )
    src_hint = f"Source: {html.escape(sla.config_source)}" if sla.config_source else "Configured thresholds"
    return (
        f'<section class="panel panel-section" aria-label="Performance Quality Gate">'
        f'<div class="panel-head"><div><h2>Performance Quality Gate (SLA / SLO)</h2>'
        f'<span class="panel-hint">{src_hint}</span></div>{badge}</div>'
        f'<div tabindex="0" role="region" aria-labelledby="cap-sla" class="table-wrapper">'
        f'<table><caption id="cap-sla" class="sr-only">SLA and SLO validation checks</caption>'
        f'<thead><tr><th scope="col">Scope</th><th scope="col">Metric</th><th scope="col" class="num">Threshold</th>'
        f'<th scope="col" class="num">Actual</th><th scope="col" class="num">Status</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div></section>"
    )


def _render_failures_and_insights(data: ReportData) -> str:
    insights = data.insights
    has_issues = bool(
        data.errors
        or data.exceptions
        or data.sla.violations
        or insights.degradation_notes
        or insights.bottleneck_hints
        or insights.recommendations
    )

    if not has_issues and len(data.endpoints) <= 1:
        return (
            '<section class="panel panel-section" aria-label="Failures and Insights">'
            '<div class="panel-head"><h2>Failures &amp; Insights</h2>'
            '<span class="panel-hint">Errors, degradation, and recommendations</span></div>'
            '<div class="empty-ok"><strong>All clear.</strong> Zero errors, exceptions, SLA violations, or degradation indicators detected.</div>'
            "</section>"
        )

    blocks: list[str] = []
    if data.errors or data.exceptions:
        err_rows = "".join(
            f"<tr><td><span class=\"method-pill\">{html.escape(e.method)}</span></td>"
            f'<th scope="row">{html.escape(e.name)}</th>'
            f'<td class="err-msg">{html.escape(e.message)}</td>'
            f'<td class="num">{_fmt_num(e.occurrences, 0)}</td></tr>'
            for e in data.errors
        )
        exc_rows = "".join(
            f'<tr><td><span class="method-pill">EXC</span></td><th scope="row">Python Exception</th>'
            f'<td class="err-msg">{html.escape(ex.message)}</td>'
            f'<td class="num">{_fmt_num(ex.count, 0)}</td></tr>'
            for ex in data.exceptions
        )
        blocks.append(
            '<div class="subblock"><h3>Error Breakdown</h3>'
            '<div tabindex="0" role="region" aria-labelledby="cap-err" class="table-wrapper">'
            '<table><caption id="cap-err" class="sr-only">Error breakdown</caption>'
            '<thead><tr><th scope="col">Type</th><th scope="col">Endpoint</th><th scope="col">Error Message</th><th scope="col" class="num">Occurrences</th></tr></thead>'
            f"<tbody>{err_rows}{exc_rows}</tbody></table></div></div>"
        )

    if len(insights.slowest_endpoints) > 1:
        slow_items = "".join(
            f"<li><strong>{html.escape(ep.method)} {html.escape(ep.name)}</strong> — "
            f"P95: {_fmt_ms(ep.p95_ms)} ms · Avg: {_fmt_ms(ep.avg_ms, 1)} ms · Error: {ep.error_rate_pct:.2f}%</li>"
            for ep in insights.slowest_endpoints[:3]
        )
        blocks.append(f'<div class="subblock"><h3>Slowest Endpoints (by P95)</h3><ul>{slow_items}</ul></div>')

    if data.sla.violations:
        viol_items = "".join(f"<li>{html.escape(v)}</li>" for v in data.sla.violations)
        blocks.append(f'<div class="subblock warn-box"><h3>SLA Violations</h3><ul>{viol_items}</ul></div>')

    if insights.degradation_notes:
        deg_items = "".join(f"<li>{html.escape(d)}</li>" for d in insights.degradation_notes)
        blocks.append(f'<div class="subblock warn-box"><h3>Performance Degradation Signals</h3><ul>{deg_items}</ul></div>')

    if insights.bottleneck_hints or insights.recommendations:
        hint_items = "".join(f"<li>{html.escape(h)}</li>" for h in insights.bottleneck_hints)
        rec_items = "".join(f"<li>{html.escape(r)}</li>" for r in insights.recommendations)
        blocks.append(
            f'<div class="subblock info-box"><h3>Investigation Recommendations</h3>'
            f"<ul>{hint_items}{rec_items}</ul></div>"
        )

    return (
        '<section class="panel panel-section" aria-label="Failures and Insights">'
        '<div class="panel-head"><h2>Failures &amp; Insights</h2>'
        '<span class="panel-hint">Observed errors, latency hotspots, SLA violations, and evidence-based next steps</span></div>'
        f'{"".join(blocks)}</section>'
    )


def _render_advanced_section(data: ReportData, is_pdf: bool) -> str:
    baseline = data.insights.baseline_comparison
    res = data.insights.resource_summary
    if not baseline and not res:
        return ""

    parts: list[str] = []
    if baseline:
        b_rows = "".join(
            f"<tr><td>{html.escape(m['label'])}</td><td class=\"num\">{html.escape(m['baseline'])}</td>"
            f'<td class="num">{html.escape(m["current"])}</td><td class="num">{html.escape(m["delta"])}</td>'
            f'<td class="num"><span class="rate-pill {"pill-bad" if m["status"] == "REGRESSION" else "pill-ok"}">'
            f'{html.escape(m["status"])}</span></td></tr>'
            for m in baseline["metrics"]
        )
        parts.append(
            f'<div class="subblock"><h3>Baseline Comparison ({html.escape(str(baseline["source"]))})</h3>'
            f'<div class="table-wrapper"><table>'
            f'<thead><tr><th scope="col">Metric</th><th scope="col" class="num">Baseline</th>'
            f'<th scope="col" class="num">Current</th><th scope="col" class="num">Delta</th><th scope="col" class="num">Status</th></tr></thead>'
            f"<tbody>{b_rows}</tbody></table></div></div>"
        )

    if res:
        res_items = "".join(
            f"<li><strong>{html.escape(str(k))}:</strong> {html.escape(str(v))}</li>"
            for k, v in res.items()
            if k != "source"
        )
        parts.append(
            f'<div class="subblock"><h3>Resource Monitoring ({html.escape(str(res.get("source", "Host")))})</h3>'
            f"<ul>{res_items}</ul></div>"
        )

    if is_pdf:
        return (
            '<section class="panel panel-section appendix-break" aria-label="Appendix Advanced Analysis">'
            '<div class="panel-head"><h2>Appendix: Comparative &amp; Resource Analysis</h2></div>'
            f'{"".join(parts)}</section>'
        )

    open_attr = " open" if (baseline and baseline.get("regressions")) else ""
    return (
        f'<details class="panel panel-section"{open_attr}>'
        f'<summary class="details-summary">Advanced Analysis (Baseline Comparison &amp; Resource Metrics)</summary>'
        f'<div class="details-body">{"".join(parts)}</div></details>'
    )


def render_html_from_data(data: ReportData, *, show_download_link: bool = True, is_pdf: bool = False) -> str:
    """Render complete HTML document from ReportData."""
    ov = data.overview
    kpi = data.kpi
    charts = render_all_charts(data)

    exec_cls = _exec_badge_class(ov.execution_status)
    sla_cls = _sla_badge_class(data.sla.status)
    spawn_str = f"{ov.spawn_rate:.4g}/s" if ov.spawn_rate else "N/A"

    if show_download_link and not is_pdf:
        actions_html = (
            '<div class="actions no-print">'
            '<a class="btn btn-outline" href="/stats/report?download=1">Download HTML</a>'
            '<a class="btn btn-primary" href="/stats/report/pdf">Download PDF</a>'
            '<button class="btn btn-ghost" type="button" onclick="window.print()">Print</button>'
            "</div>"
        )
    elif not is_pdf:
        actions_html = (
            '<div class="actions no-print">'
            '<button class="btn btn-primary" type="button" onclick="window.print()">Print / Save PDF</button>'
            "</div>"
        )
    else:
        actions_html = ""

    endpoint_rows = "".join(_render_endpoint_row(ep, is_agg=False) for ep in data.endpoints)
    agg_row = _render_endpoint_row(data.aggregated, is_agg=True)
    pct_rows = "".join(_render_percentile_row(ep, is_agg=False) for ep in data.endpoints)
    pct_agg = _render_percentile_row(data.aggregated, is_agg=True)
    summary_bullets = "".join(f"<li>{html.escape(item)}</li>" for item in data.insights.executive_summary)

    # Progressive disclosure: technical execution metadata collapsible on HTML, compact inline on PDF.
    tech_meta_html = (
        '<details class="meta-details no-print">'
        "<summary>Execution &amp; Sampling Metadata</summary>"
        '<div class="meta-grid">'
        f"<div><span>Started (UTC):</span> <strong>{html.escape(ov.start_utc)}</strong></div>"
        f"<div><span>Completed (UTC):</span> <strong>{html.escape(ov.end_utc)}</strong></div>"
        f"<div><span>Local Timezone:</span> <strong>{html.escape(ov.local_timezone)}</strong></div>"
        f"<div><span>Sampling Interval:</span> <strong>{ov.sampling_interval_sec}s</strong></div>"
        f"<div><span>Think Time:</span> <strong>{ov.think_time:g}s</strong></div>"
        f"<div><span>Timeouts (Conn/Read):</span> <strong>{ov.connect_timeout:g}s / {ov.response_timeout:g}s</strong></div>"
        f"<div><span>Locustfile:</span> <strong>{html.escape(ov.locustfile)}</strong></div>"
        f"<div><span>Execution Note:</span> <strong>{html.escape(ov.execution_reason)}</strong></div>"
        "</div></details>"
    )

    filter_toolbar = (
        '<div class="table-controls no-print">'
        '<input id="ep-search" type="search" placeholder="Filter endpoints..." aria-label="Filter endpoints">'
        '<select id="ep-status-filter" aria-label="Filter by status">'
        '<option value="all">All Endpoints</option>'
        '<option value="failed">With Failures</option>'
        '<option value="sla_failed">SLA Failed</option>'
        "</select></div>"
        if len(data.endpoints) > 1 and not is_pdf
        else ""
    )

    sortable_cols = [
        ("text", "Method", False),
        ("text", "Endpoint", False),
        ("number", "Requests", True),
        ("number", "Failures", True),
        ("number", "Error %", True),
        ("number", "Median", True),
        ("number", "Avg", True),
        ("number", "Min", True),
        ("number", "Actual Max", True),
        ("number", "P95", True),
        ("number", "P99", True),
        ("number", "RPS", True),
        ("text", "SLA", True),
    ]
    if is_pdf:
        ep_headers = "".join(
            f'<th scope="col"{" class=\"num\"" if is_num else ""}>{lbl}</th>' for _, lbl, is_num in sortable_cols
        )
    else:
        ep_headers = "".join(
            f'<th scope="col" data-type="{dtype}"{" class=\"num\"" if is_num else ""}>'
            f'<button type="button" commandfor="endpoint-table" command="--sort" aria-description="Sortable">{lbl}'
            f'<span class="sort-icon" aria-hidden="true"></span></button></th>'
            for dtype, lbl, is_num in sortable_cols
        )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Locust Performance Report — {html.escape(ov.target_url)}</title>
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
    .container {{ max-inline-size: 1260px; margin-inline: auto; padding: 24px 20px 44px; }}
    .hero {{
      background: linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #0c4a6e 100%);
      color: #f8fafc;
      border-radius: 16px;
      padding: 22px 26px;
      display: flex;
      flex-wrap: wrap;
      gap: 16px;
      align-items: safe center;
      justify-content: space-between;
      box-shadow: 0 10px 25px -10px rgba(15, 23, 42, 0.35);
    }}
    .hero-title {{ display: flex; flex-direction: column; gap: 5px; min-inline-size: 0; }}
    .eyebrow {{ font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.08em; color: #7dd3fc; font-weight: 700; }}
    .hero h1 {{ font-size: clamp(1.25rem, 2.3vw, 1.65rem); font-weight: 800; word-break: break-word; }}
    .hero-meta {{ display: flex; flex-wrap: wrap; gap: 7px; margin-block-start: 4px; }}
    .meta-chip {{
      background: rgba(255, 255, 255, 0.1);
      border: 1px solid rgba(255, 255, 255, 0.16);
      border-radius: 999px;
      padding: 3px 10px;
      font-size: 12px;
      color: #e2e8f0;
    }}
    .hero-right {{ display: flex; flex-direction: column; align-items: flex-end; gap: 10px; }}
    .badge-row {{ display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }}
    .status-badge, .inline-badge {{
      padding: 5px 12px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 800;
      letter-spacing: 0.03em;
      white-space: nowrap;
    }}
    .badge-pass {{ background: #10b981; color: #022c22; }}
    .badge-warn {{ background: #fbbf24; color: #451a03; }}
    .badge-fail {{ background: #f87171; color: #450a0a; }}
    .badge-neutral {{ background: #cbd5e1; color: #1e293b; }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    .btn {{
      display: inline-flex;
      align-items: center;
      padding: 7px 13px;
      border-radius: 8px;
      font-size: 12.5px;
      font-weight: 600;
      text-decoration: none;
      cursor: pointer;
      border: 1px solid transparent;
      transition: background-color 0.15s ease, transform 0.15s ease;
    }}
    .btn:hover {{ transform: translateY(-1px); }}
    .btn-primary {{ background: #38bdf8; color: #082f49; }}
    .btn-outline {{ background: rgba(255, 255, 255, 0.12); color: #f8fafc; border-color: rgba(255, 255, 255, 0.25); }}
    .btn-ghost {{ background: transparent; color: #cbd5e1; border-color: rgba(255, 255, 255, 0.18); }}

    .meta-details {{
      margin-block-start: 12px;
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 10px 16px;
      font-size: 12.5px;
    }}
    .meta-details summary {{ cursor: pointer; font-weight: 600; color: #334155; }}
    .meta-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 8px 16px;
      margin-block-start: 10px;
      padding-block-start: 10px;
      border-block-start: 1px solid var(--line);
      color: var(--muted);
    }}
    .meta-grid strong {{ color: var(--ink); }}

    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 14px;
      margin-block-start: 16px;
    }}
    .kpi-card {{
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 15px 17px;
      position: relative;
      overflow: clip;
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
      break-inside: avoid;
      transition: box-shadow 0.15s ease;
    }}
    .kpi-card:hover {{ box-shadow: 0 6px 18px -8px rgba(15, 23, 42, 0.15); }}
    .kpi-card::before {{
      content: "";
      position: absolute;
      inset-block-start: 0;
      inset-inline: 0;
      block-size: 4px;
      background: var(--accent, var(--brand));
    }}
    .kpi-label {{ font-size: 11.5px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
    .kpi-value {{ font-size: 1.6rem; font-weight: 800; margin-block: 4px 2px; font-variant-numeric: tabular-nums; }}
    .kpi-sub {{ font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }}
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

    .charts-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
      gap: 14px;
      margin-block-start: 16px;
    }}
    .panel {{
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 16px 18px;
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
      break-inside: avoid;
    }}
    .panel-section {{ margin-block-start: 16px; }}
    .panel-head {{ display: flex; justify-content: space-between; align-items: center; margin-block-end: 12px; gap: 10px; flex-wrap: wrap; }}
    .panel-head h2 {{ font-size: 15px; font-weight: 700; }}
    .panel-hint {{ font-size: 12px; color: var(--muted); display: block; }}

    .table-controls {{ display: flex; gap: 8px; align-items: center; }}
    .table-controls input, .table-controls select {{
      padding: 6px 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      font-size: 12.5px;
      background: #ffffff;
      color: var(--ink);
    }}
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
      font-size: 12.5px;
      font-variant-numeric: tabular-nums;
    }}
    thead th {{
      position: sticky;
      inset-block-start: 0;
      background: #f1f5f9;
      color: #334155;
      font-weight: 700;
      text-align: left;
      padding: 9px 11px;
      border-block-end: 1px solid var(--line);
      white-space: nowrap;
    }}
    thead th:has(> button) {{ padding: 0; }}
    thead th button {{
      display: flex;
      align-items: center;
      gap: 4px;
      inline-size: 100%;
      padding: 9px 11px;
      background: transparent;
      border: 0;
      font: inherit;
      color: inherit;
      cursor: pointer;
      min-block-size: 32px;
      text-align: left;
    }}
    thead th.num button {{ justify-content: flex-end; }}
    thead th button:focus-visible {{ outline: 2px solid var(--brand); outline-offset: -2px; }}
    .sort-icon::after {{ content: "↕"; opacity: 0.35; font-size: 11px; }}
    th[aria-sort="ascending"] .sort-icon::after {{ content: "↑"; opacity: 1; color: var(--brand); }}
    th[aria-sort="descending"] .sort-icon::after {{ content: "↓"; opacity: 1; color: var(--brand); }}

    tbody td, tbody th, tfoot td, tfoot th {{
      padding: 9px 11px;
      border-block-end: 1px solid #f1f5f9;
      text-align: left;
      font-weight: 500;
    }}
    tbody tr:nth-child(even) {{ background: #fafcff; }}
    tbody tr:hover {{ background: #f0f9ff; }}
    tr.agg-row {{ background: #f0f9ff; font-weight: 700; }}
    tr.agg-row th, tr.agg-row td {{ font-weight: 700; border-block-start: 2px solid #bae6fd; border-block-end: none; }}
    .num {{ text-align: right !important; white-space: nowrap; }}
    .method-pill {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 6px;
      font-size: 11px;
      font-weight: 700;
      background: #e0f2fe;
      color: #0369a1;
    }}
    .agg-pill {{ background: #0284c7; color: #ffffff; }}
    .rate-pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }}
    .pill-ok {{ background: var(--ok-bg); color: var(--ok); }}
    .pill-bad {{ background: var(--fail-bg); color: var(--fail); }}
    .pill-neutral {{ background: #f1f5f9; color: #475569; }}
    .err-msg {{ color: #b91c1c; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12px; word-break: break-word; }}
    .empty-ok {{
      background: var(--ok-bg);
      border: 1px solid #a7f3d0;
      color: #065f46;
      padding: 12px 15px;
      border-radius: 10px;
      font-size: 13px;
    }}
    .empty-neutral {{
      background: #f8fafc;
      border: 1px solid var(--line);
      color: #334155;
      padding: 12px 15px;
      border-radius: 10px;
      font-size: 13px;
    }}
    .subblock + .subblock {{ margin-block-start: 14px; }}
    .subblock h3 {{ font-size: 13.5px; margin-block-end: 6px; color: #1e293b; }}
    .subblock ul {{ margin: 0; padding-inline-start: 18px; font-size: 13px; }}
    .warn-box {{ background: var(--warn-bg); border: 1px solid #fde68a; border-radius: 10px; padding: 11px 14px; }}
    .info-box {{ background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 10px; padding: 11px 14px; }}
    .details-summary {{ cursor: pointer; font-weight: 700; font-size: 14.5px; }}
    .details-body {{ margin-block-start: 12px; }}

    .chart-hover {{ cursor: pointer; }}
    #chart-tooltip {{
      position: fixed;
      z-index: 9999;
      pointer-events: none;
      background: #0f172a;
      color: #f8fafc;
      padding: 5px 9px;
      border-radius: 7px;
      font-size: 11.5px;
      font-weight: 600;
      box-shadow: 0 6px 16px rgba(15, 23, 42, 0.25);
      opacity: 0;
      transition: opacity 0.1s ease;
      white-space: nowrap;
    }}
    .footer {{ margin-block-start: 18px; text-align: center; font-size: 11.5px; color: var(--muted); }}
    .sr-only {{ position: absolute; inline-size: 1px; block-size: 1px; overflow: clip; clip-path: inset(50%); white-space: nowrap; }}

    @page {{ size: A4 landscape; margin: 8mm 10mm; }}
    @media print {{
      body {{ background: #ffffff; font-size: 11.5px; }}
      .container {{ max-inline-size: none; padding: 0; }}
      .no-print, #chart-tooltip {{ display: none !important; }}
      .hero {{ padding: 14px 18px; border-radius: 12px; box-shadow: none; }}
      .hero h1 {{ font-size: 1.3rem; }}
      .kpi-grid {{ margin-block-start: 10px; gap: 9px; }}
      .kpi-card {{ padding: 10px 12px; border-radius: 10px; box-shadow: none; }}
      .kpi-value {{ font-size: 1.3rem; }}
      .takeaway {{ margin-block-start: 10px; padding: 10px 14px; border-radius: 10px; }}
      .takeaway ul {{ font-size: 11.5px; }}
      .charts-grid {{ margin-block-start: 10px; gap: 10px; grid-template-columns: repeat(2, 1fr); }}
      .panel {{ padding: 11px 13px; border-radius: 10px; box-shadow: none; }}
      .panel-section {{ margin-block-start: 10px; }}
      .panel-head {{ margin-block-end: 8px; }}
      .panel-head h2 {{ font-size: 13px; }}
      table {{ font-size: 11px; }}
      thead th, tbody td, tbody th, tfoot td, tfoot th {{ padding: 6px 8px; }}
      .table-wrapper {{ overflow: visible; }}
      thead th {{ position: static; }}
      thead {{ display: table-header-group; }}
      .appendix-break {{ break-before: page; }}
      .footer {{ margin-block-start: 10px; }}
    }}
  </style>
</head>
<body>
  <main class="container">
    <header class="hero">
      <div class="hero-title">
        <span class="eyebrow">Locust Performance Report · {html.escape(ov.test_type)} · Env: {html.escape(ov.environment_name)}</span>
        <h1>Target: {html.escape(ov.target_url)}</h1>
        <div class="hero-meta">
          <span class="meta-chip">Scenario: {html.escape(ov.scenario_name)}</span>
          <span class="meta-chip">Duration: {html.escape(ov.duration_label)}</span>
          <span class="meta-chip">Users: {html.escape(str(ov.configured_users))} (Peak: {ov.peak_users})</span>
          <span class="meta-chip">Spawn Rate: {html.escape(spawn_str)}</span>
          <span class="meta-chip">Think: {ov.think_time:g}s</span>
          <span class="meta-chip">Started: {html.escape(ov.start_utc)}</span>
        </div>
      </div>
      <div class="hero-right">
        <div class="badge-row">
          <span class="status-badge {exec_cls}">EXECUTION: {html.escape(ov.execution_status)}</span>
          <span class="status-badge {sla_cls}">SLA: {html.escape(data.sla.status)}</span>
        </div>
        {actions_html}
      </div>
    </header>

    {"" if is_pdf else tech_meta_html}

    <section class="kpi-grid" aria-label="Key performance indicators">
      <article class="kpi-card" style="--accent: #0ea5e9">
        <div class="kpi-label">Total Requests</div>
        <div class="kpi-value">{_fmt_num(kpi.total_requests, 0)}</div>
        <div class="kpi-sub">Success rate: <strong>{kpi.success_rate_pct:.1f}%</strong></div>
        <div class="progress-track"><div class="progress-bar" style="width: {kpi.success_rate_pct:.1f}%"></div></div>
      </article>
      <article class="kpi-card" style="--accent: #10b981">
        <div class="kpi-label">Throughput (RPS)</div>
        <div class="kpi-value">{_fmt_num(kpi.avg_rps, 2)} <small style="font-size:0.8rem;font-weight:600">req/s</small></div>
        <div class="kpi-sub">Peak: {_fmt_num(kpi.peak_rps, 2)}/s · Current: {_fmt_num(kpi.current_rps, 2)}/s</div>
      </article>
      <article class="kpi-card" style="--accent: #6366f1">
        <div class="kpi-label">Median Latency (P50)</div>
        <div class="kpi-value">{_fmt_ms(kpi.p50_ms, 0)} <small style="font-size:0.8rem;font-weight:600">ms</small></div>
        <div class="kpi-sub">Average: {_fmt_ms(kpi.avg_ms, 1)} ms · Min: {_fmt_ms(kpi.min_ms, 0)} ms</div>
      </article>
      <article class="kpi-card" style="--accent: #f59e0b">
        <div class="kpi-label">Tail Latency (P95 / P99)</div>
        <div class="kpi-value">{_fmt_ms(kpi.p95_ms, 0)} <small style="font-size:0.8rem;font-weight:600">ms</small></div>
        <div class="kpi-sub">P99: {_fmt_ms(kpi.p99_ms, 0)} ms · Actual Max: {_fmt_ms(kpi.actual_max_ms, 0)} ms</div>
      </article>
      <article class="kpi-card" style="--accent: {'#10b981' if kpi.total_failures == 0 else '#ef4444'}">
        <div class="kpi-label">Failures &amp; Error Rate</div>
        <div class="kpi-value" style="color: {'#059669' if kpi.total_failures == 0 else '#dc2626'}">{_fmt_num(kpi.total_failures, 0)}</div>
        <div class="kpi-sub">Error rate: {kpi.error_rate_pct:.2f}% ({_fmt_num(kpi.fail_per_sec, 2)}/s)</div>
      </article>
    </section>

    <section class="takeaway" aria-label="Executive Summary">
      <h2>Executive Summary</h2>
      <ul>{summary_bullets}</ul>
    </section>

    <section class="charts-grid" aria-label="Performance Visualization">
      <article class="panel">
        <div class="panel-head"><h2>Latency Percentile Distribution</h2><span class="panel-hint">P50–P99 and Actual Max (ms)</span></div>
        {charts["percentile"]}
      </article>
      <article class="panel">
        <div class="panel-head"><h2>Throughput &amp; Failures Over Time</h2><span class="panel-hint">Sampling interval: {ov.sampling_interval_sec}s</span></div>
        {charts["throughput"]}
      </article>
      <article class="panel">
        <div class="panel-head"><h2>Response Time Trend</h2><span class="panel-hint">Median (P50) vs Tail (P95)</span></div>
        {charts["latency"]}
      </article>
      <article class="panel">
        <div class="panel-head"><h2>Concurrent Users Over Time</h2><span class="panel-hint">Active virtual users</span></div>
        {charts["users"]}
      </article>
    </section>

    {_render_sla_section(data)}

    <section class="panel panel-section" aria-label="Endpoint Statistics">
      <div class="panel-head">
        <div><h2>Endpoint Statistics</h2><span class="panel-hint">Response times in milliseconds (ms)</span></div>
        {filter_toolbar}
      </div>
      <div tabindex="0" role="region" aria-labelledby="cap-requests" class="table-wrapper">
        <table id="endpoint-table">
          <caption id="cap-requests" class="sr-only">Request statistics by endpoint</caption>
          <thead><tr>{ep_headers}</tr></thead>
          <tbody>{endpoint_rows}</tbody>
          <tfoot>{agg_row}</tfoot>
        </table>
      </div>
      <div id="sort-status" role="status" class="sr-only"></div>
    </section>

    <section class="panel panel-section" aria-label="Response Time Percentiles">
      <div class="panel-head">
        <div><h2>Response Time Percentiles (ms)</h2><span class="panel-hint">P50–P99 and Actual Max</span></div>
      </div>
      <div tabindex="0" role="region" aria-labelledby="cap-pct" class="table-wrapper">
        <table>
          <caption id="cap-pct" class="sr-only">Response time percentiles by endpoint</caption>
          <thead>
            <tr>
              <th scope="col">Method</th><th scope="col">Endpoint</th>
              <th scope="col" class="num">50%</th><th scope="col" class="num">60%</th><th scope="col" class="num">70%</th>
              <th scope="col" class="num">80%</th><th scope="col" class="num">90%</th><th scope="col" class="num">95%</th>
              <th scope="col" class="num">99%</th><th scope="col" class="num">Actual Max</th>
              <th scope="col" class="num">Avg Size</th><th scope="col" class="num">Requests</th>
            </tr>
          </thead>
          <tbody>{pct_rows}</tbody>
          <tfoot>{pct_agg}</tfoot>
        </table>
      </div>
    </section>

    {_render_failures_and_insights(data)}
    {_render_advanced_section(data, is_pdf=is_pdf)}

    <footer class="footer">
      Generated by Locust 2.47.0 · Scenario: <code>{html.escape(ov.locustfile)}</code> · Timezone: {html.escape(ov.local_timezone)} (timestamps in UTC)
    </footer>
  </main>

  <div id="chart-tooltip" role="tooltip" aria-hidden="true"></div>
  <script>
  (() => {{
    // Interactive SVG tooltips
    const tip = document.getElementById('chart-tooltip');
    if (tip) {{
      document.addEventListener('pointerover', (e) => {{
        const target = e.target.closest('.chart-hover');
        if (!target) return;
        tip.textContent = target.getAttribute('data-tip') || '';
        tip.style.opacity = tip.textContent ? '1' : '0';
      }});
      document.addEventListener('pointermove', (e) => {{
        if (tip.style.opacity !== '1') return;
        tip.style.left = Math.min(e.clientX + 12, window.innerWidth - 260) + 'px';
        tip.style.top = Math.max(e.clientY - 34, 8) + 'px';
      }});
      document.addEventListener('pointerout', (e) => {{
        if (e.target.closest('.chart-hover')) tip.style.opacity = '0';
      }});
    }}

    // Accessible sortable endpoint table
    const table = document.getElementById('endpoint-table');
    if (table && table.tBodies[0]) {{
      const tbody = table.tBodies[0];
      const status = document.getElementById('sort-status');
      const collator = new Intl.Collator(undefined, {{ numeric: true, sensitivity: 'base' }});
      const sortBy = (button) => {{
        const th = button.closest('th');
        const dir = th.getAttribute('aria-sort') === 'ascending' ? 'descending' : 'ascending';
        for (const h of table.tHead.rows[0].cells) h.removeAttribute('aria-sort');
        th.setAttribute('aria-sort', dir);
        const idx = th.cellIndex;
        const isNum = th.dataset.type === 'number';
        const factor = dir === 'ascending' ? 1 : -1;
        const rows = [...tbody.rows].sort((a, b) => {{
          const va = a.cells[idx].dataset.value ?? a.cells[idx].textContent.trim();
          const vb = b.cells[idx].dataset.value ?? b.cells[idx].textContent.trim();
          if (isNum) return factor * ((parseFloat(va) || 0) - (parseFloat(vb) || 0));
          return factor * collator.compare(va, vb);
        }});
        for (const row of rows) tbody.moveBefore ? tbody.moveBefore(row, null) : tbody.appendChild(row);
        if (status) status.textContent = `Sorted by ${{button.textContent.trim()}}, ${{dir}}, ${{rows.length}} rows`;
      }};
      table.addEventListener('command', (ev) => {{
        if (ev.command === '--sort') sortBy(ev.source);
      }});
      if (!('commandForElement' in HTMLButtonElement.prototype)) {{
        for (const btn of table.tHead.querySelectorAll('button[command="--sort"]')) {{
          btn.addEventListener('click', () => sortBy(btn));
        }}
      }}

      // Endpoint search & status filter
      const search = document.getElementById('ep-search');
      const filter = document.getElementById('ep-status-filter');
      const applyFilter = () => {{
        const q = (search ? search.value : '').trim().toLowerCase();
        const f = filter ? filter.value : 'all';
        for (const row of tbody.rows) {{
          const nameMatch = !q || (row.dataset.name || '').includes(q);
          const statusMatch =
            f === 'all' ||
            (f === 'failed' && row.dataset.hasFail === '1') ||
            (f === 'sla_failed' && row.dataset.sla === 'FAILED');
          row.hidden = !(nameMatch && statusMatch);
        }}
      }};
      if (search) search.addEventListener('input', applyFilter);
      if (filter) filter.addEventListener('change', applyFilter);
    }}
  }})();
  </script>
</body>
</html>
"""
