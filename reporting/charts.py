"""Clean, high-resolution inline SVG charts for HTML and PDF reports."""

from __future__ import annotations

import html

from .models import ReportData


def _fmt_num(val: float | int | None, digits: int = 1) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, int) or digits == 0:
        return f"{int(round(val)):,}"
    return f"{float(val):,.{digits}f}"


def _empty_svg(message: str, aria_label: str) -> str:
    return (
        f'<svg viewBox="0 0 520 210" role="img" aria-label="{html.escape(aria_label)}">'
        f'<rect x="1" y="1" width="518" height="208" rx="10" fill="#f8fafc" stroke="#e2e8f0" stroke-dasharray="4 4"/>'
        f'<text x="260" y="108" text-anchor="middle" fill="#64748b" font-size="12.5" font-weight="600">'
        f"{html.escape(message)}</text></svg>"
    )


def render_percentile_chart(data: ReportData) -> str:
    """1. Latency Percentile Distribution (P50 through P99 + Actual Max)."""
    bars = data.percentile_bars
    numeric_vals = [float(v) for _, v, _ in bars if v is not None]
    if not numeric_vals:
        return _empty_svg("No latency samples recorded", "Latency Percentile Distribution")

    max_val = max(max(numeric_vals), 1.0)
    width, row_h, pad_top = 520, 27, 8
    height = pad_top + len(bars) * row_h + 8
    bar_x, bar_max_w = 72, 332

    rows_svg = []
    for idx, (label, val, color) in enumerate(bars):
        y = pad_top + idx * row_h
        if val is None:
            w = 0.0
            val_txt = "N/A"
        else:
            w = max(4.0, (val / max_val) * bar_max_w) if val > 0 else 3.0
            val_txt = f"{_fmt_num(val, 0)} ms"

        tip = html.escape(f"{label}: {val_txt}")
        rows_svg.append(
            f'<g class="chart-hover" data-tip="{tip}">'
            f'<text x="{bar_x - 10}" y="{y + 17}" text-anchor="end" fill="#475569" font-size="11.5" font-weight="600">'
            f"{html.escape(label)}</text>"
            f'<rect x="{bar_x}" y="{y + 4}" width="{bar_max_w}" height="18" rx="6" fill="#f1f5f9"/>'
            f'<rect x="{bar_x}" y="{y + 4}" width="{w:.1f}" height="18" rx="6" fill="{color}"/>'
            f'<text x="{bar_x + w + 8:.1f}" y="{y + 17}" fill="#0f172a" font-size="11.5" font-weight="700">'
            f"{val_txt}</text>"
            f"</g>"
        )

    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Latency Percentile Distribution">'
        f'{"".join(rows_svg)}</svg>'
    )


def _render_time_series_svg(
    times: list[str],
    series_a: list[float],
    series_b: list[float] | None,
    *,
    label_a: str,
    label_b: str | None,
    color_a: str,
    color_b: str | None,
    unit: str,
    grad_id: str,
    aria_label: str,
    integer_y: bool = False,
) -> str:
    if not times or not series_a:
        return _empty_svg("No time-series samples recorded", aria_label)

    # Ensure single-point runs render cleanly as a flat segment across the plot.
    if len(times) == 1:
        times = [times[0], times[0]]
        series_a = [series_a[0], series_a[0]]
        if series_b is not None:
            series_b = [series_b[0], series_b[0]]

    width, height = 520, 230
    left, right, top, bottom = 52, 18, 28, 34
    plot_w, plot_h = width - left - right, height - top - bottom

    n = len(series_a)
    max_b = max(series_b, default=0.0) if series_b is not None else 0.0
    max_y = max(max(series_a, default=0.0), max_b, 1.0) * 1.15

    def pt_x(i: int) -> float:
        return left + (i / max(n - 1, 1)) * plot_w

    def pt_y(v: float) -> float:
        return top + plot_h - (min(max(v, 0.0), max_y) / max_y) * plot_h

    grid = []
    for step in range(5):
        frac = step / 4
        y = top + plot_h - frac * plot_h
        val = frac * max_y
        digits = 0 if (integer_y or (unit == "ms") or max_y >= 20) else 1
        grid.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" stroke="#e2e8f0" stroke-dasharray="3 3"/>'
            f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" fill="#64748b" font-size="10.5">'
            f"{_fmt_num(val, digits)}</text>"
        )

    pts_a = [(pt_x(i), pt_y(v)) for i, v in enumerate(series_a)]
    poly_a = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts_a)
    area_a = f"{pts_a[0][0]:.1f},{top + plot_h:.1f} {poly_a} {pts_a[-1][0]:.1f},{top + plot_h:.1f}"

    poly_b_svg = ""
    if series_b is not None and color_b:
        pts_b = [(pt_x(i), pt_y(v)) for i, v in enumerate(series_b)]
        poly_b = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts_b)
        poly_b_svg = (
            f'<polyline points="{poly_b}" fill="none" stroke="{color_b}" stroke-width="2" '
            f'stroke-dasharray="5 3" stroke-linecap="round"/>'
        )

    # Keep SVG lightweight on large datasets while retaining interactive hover points.
    stride = 1 if n <= 40 else max(n // 35, 1)
    dots = []
    for i in range(n):
        if i % stride != 0 and i != n - 1:
            continue
        x, y = pts_a[i]
        val_a_str = _fmt_num(series_a[i], 0 if integer_y or unit == "ms" else 2)
        if series_b is not None and label_b:
            val_b_str = _fmt_num(series_b[i], 0 if integer_y or unit == "ms" else 2)
            tip = f"{times[i]} | {label_a}: {val_a_str} {unit} | {label_b}: {val_b_str} {unit}"
        else:
            tip = f"{times[i]} | {label_a}: {val_a_str} {unit}"
        dots.append(
            f'<circle class="chart-hover" cx="{x:.1f}" cy="{y:.1f}" r="4.2" fill="{color_a}" '
            f'fill-opacity="0.88" stroke="#ffffff" stroke-width="1.2" data-tip="{html.escape(tip)}">'
            f"<title>{html.escape(tip)}</title></circle>"
        )

    x_labels = []
    for idx in sorted({0, (n - 1) // 2, n - 1}):
        anchor = "start" if idx == 0 else ("end" if idx == n - 1 else "middle")
        x_labels.append(
            f'<text x="{pt_x(idx):.1f}" y="{height - 10}" text-anchor="{anchor}" fill="#64748b" font-size="10.5">'
            f"{html.escape(times[idx])}</text>"
        )

    legend_b = ""
    if label_b and color_b:
        legend_b = (
            f'<rect x="148" y="-8" width="12" height="4" rx="2" fill="{color_b}"/>'
            f'<text x="165" y="-3" fill="#334155" font-size="11" font-weight="600">{html.escape(label_b)}</text>'
        )

    legend = (
        f'<g transform="translate({left}, 14)">'
        f'<rect x="0" y="-8" width="12" height="4" rx="2" fill="{color_a}"/>'
        f'<text x="17" y="-3" fill="#334155" font-size="11" font-weight="600">{html.escape(label_a)}</text>'
        f"{legend_b}"
        f'<text x="{plot_w}" y="-3" text-anchor="end" fill="#64748b" font-size="10.5">Unit: {html.escape(unit)}</text>'
        f"</g>"
    )

    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(aria_label)}">'
        f'<defs><linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{color_a}" stop-opacity="0.26"/>'
        f'<stop offset="100%" stop-color="{color_a}" stop-opacity="0.02"/>'
        f"</linearGradient></defs>"
        f'{legend}{"".join(grid)}'
        f'<polygon points="{area_a}" fill="url(#{grad_id})"/>'
        f'<polyline points="{poly_a}" fill="none" stroke="{color_a}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
        f'{poly_b_svg}{"".join(dots)}{"".join(x_labels)}</svg>'
    )


def render_all_charts(data: ReportData) -> dict[str, str]:
    """Generate the 4 prioritized SVG charts from ReportData."""
    times = [p.time_short for p in data.series]
    return {
        "percentile": render_percentile_chart(data),
        "throughput": _render_time_series_svg(
            times,
            [p.rps for p in data.series],
            [p.fail_per_sec for p in data.series],
            label_a="Throughput (RPS)",
            label_b="Failures/s",
            color_a="#0ea5e9",
            color_b="#ef4444",
            unit="req/s",
            grad_id="gradRps",
            aria_label="Throughput and Failures Over Time",
        ),
        "latency": _render_time_series_svg(
            times,
            [p.p50_ms for p in data.series],
            [p.p95_ms for p in data.series],
            label_a="Median (P50)",
            label_b="Tail (P95)",
            color_a="#10b981",
            color_b="#6366f1",
            unit="ms",
            grad_id="gradLat",
            aria_label="Response Time Trend",
        ),
        "users": _render_time_series_svg(
            times,
            [float(p.user_count) for p in data.series],
            None,
            label_a="Concurrent Users",
            label_b=None,
            color_a="#8b5cf6",
            color_b=None,
            unit="users",
            grad_id="gradUsers",
            aria_label="Concurrent Users Over Time",
            integer_y=True,
        ),
    }
