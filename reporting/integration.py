"""Locust integration: hooks HTML/PDF report generation, SLA quality gate, and Web UI PDF route."""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from flask import make_response, send_file
import locust.html
import locust.main
import locust.stats as locust_stats
import locust.web
from locust.util.date import format_safe_timestamp

from .analysis import analyze_report_data, export_run_summary_json
from .collector import collect_report_data
from .html_renderer import render_html_from_data
from .models import ReportData
from .pdf_exporter import convert_html_to_pdf
from .sla import evaluate_sla, load_sla_config, resolve_sla_config_path

logger = logging.getLogger(__name__)


def build_report_data(environment: Any) -> ReportData:
    """Single source of truth builder used by HTML, PDF, and SLA quality-gate evaluation."""
    data = collect_report_data(environment)
    sla_path = resolve_sla_config_path(environment)
    sla_cfg = load_sla_config(sla_path)
    data.sla = evaluate_sla(data, sla_cfg, config_source=str(sla_path) if sla_path else None)
    data.insights = analyze_report_data(environment, data)
    return data


def build_html_report(environment: Any, show_download_link: bool = True, theme: str = "") -> str:
    """Locust-compatible HTML report entrypoint."""
    del theme
    data = build_report_data(environment)
    return render_html_from_data(data, show_download_link=show_download_link, is_pdf=False)


def install_reporting(events: Any) -> None:
    """Register reporting hooks, optional SLA CLI flags, and automatic HTML -> PDF export."""
    locust_stats.HISTORY_STATS_INTERVAL_SEC = 1
    locust.html.get_html_report = build_html_report
    locust.main.get_html_report = build_html_report
    locust.web.get_html_report = build_html_report

    state: dict[str, Any] = {"env": None}

    @events.init_command_line_parser.add_listener
    def _register_reporting_args(parser: Any) -> None:
        parser.add_argument(
            "--sla-config",
            type=str,
            default="",
            include_in_web_ui=False,
            env_var="LOCUST_SLA_CONFIG",
            help="Optional path to SLA/SLO JSON config for automated quality gate evaluation.",
        )
        parser.add_argument(
            "--fail-on-sla",
            action="store_true",
            default=False,
            include_in_web_ui=False,
            env_var="LOCUST_FAIL_ON_SLA",
            help="Exit with nonzero status code when SLA evaluation fails.",
        )
        parser.add_argument(
            "--baseline",
            type=str,
            default="",
            include_in_web_ui=False,
            env_var="LOCUST_BASELINE_FILE",
            help="Optional baseline summary JSON file for regression comparison.",
        )
        parser.add_argument(
            "--save-summary",
            type=str,
            default="",
            include_in_web_ui=False,
            env_var="LOCUST_SAVE_SUMMARY",
            help="Optional output path to save normalized run summary JSON.",
        )
        parser.add_argument(
            "--test-env",
            type=str,
            default=os.environ.get("LOCUST_TEST_ENV", "local"),
            include_in_web_ui=False,
            help="Environment label shown in reports (default: local).",
        )
        parser.add_argument(
            "--test-type",
            type=str,
            default=os.environ.get("LOCUST_TEST_TYPE", "Stress Test"),
            include_in_web_ui=False,
            help="Test type label shown in reports (default: Stress Test).",
        )
        parser.add_argument(
            "--include-system-metrics",
            action="store_true",
            default=False,
            include_in_web_ui=False,
            env_var="LOCUST_INCLUDE_SYSTEM_METRICS",
            help="Include local load-generator CPU/memory snapshot in Advanced Analysis.",
        )

    @events.init.add_listener
    def _setup_reporting(environment: Any, **_kwargs: Any) -> None:
        state["env"] = environment
        if not environment.web_ui:
            return

        environment.web_ui.template_args["extended_csv_files"] = [
            {"href": "./stats/report/pdf", "title": "Download Report (PDF)"},
        ]

        @environment.web_ui.app.route("/stats/report/pdf")
        @environment.web_ui.auth_required_if_enabled
        def download_pdf_report():
            data = build_report_data(environment)
            pdf_html = render_html_from_data(data, show_download_link=False, is_pdf=True)
            ts = format_safe_timestamp(environment.stats.start_time)
            host_part = f"_{environment.host}" if environment.host else ""
            safe_name = f"Locust_{ts}_{environment.locustfile}{host_part}.pdf".replace("://", "_").replace("/", "_")

            with tempfile.TemporaryDirectory(prefix="locust_web_pdf_") as tmp_dir:
                tmp_html = Path(tmp_dir) / "report.html"
                tmp_pdf = Path(tmp_dir) / "report.pdf"
                tmp_html.write_text(pdf_html, encoding="utf-8")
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

    @events.quitting.add_listener
    def _on_quitting(environment: Any, **_kwargs: Any) -> None:
        environment._report_end_ts = time.time()
        opts = getattr(environment, "parsed_options", None)
        if not opts:
            return

        data = build_report_data(environment)
        if getattr(opts, "fail_on_sla", False) and data.sla.status == "FAILED":
            logger.error("SLA Quality Gate FAILED; setting process exit code to 1.")
            environment.process_exit_code = 1

        summary_out = getattr(opts, "save_summary", "")
        if summary_out:
            out_path = Path(summary_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(export_run_summary_json(data), indent=2), encoding="utf-8")

    @events.quit.add_listener
    def _export_headless_pdf(**_kwargs: Any) -> None:
        env = state["env"]
        html_opt = getattr(getattr(env, "parsed_options", None), "html_file", None)
        if not html_opt:
            return
        html_path = Path(html_opt)
        if not html_path.is_file():
            return

        # Render print-optimized PDF HTML from the exact same ReportData source of truth.
        try:
            data = build_report_data(env)
            pdf_html = render_html_from_data(data, show_download_link=False, is_pdf=True)
            with tempfile.TemporaryDirectory(prefix="locust_headless_pdf_") as tmp_dir:
                tmp_html = Path(tmp_dir) / "report_print.html"
                tmp_html.write_text(pdf_html, encoding="utf-8")
                pdf_path = convert_html_to_pdf(tmp_html, html_path.with_suffix(".pdf"))
            logger.info("PDF report saved to %s", pdf_path)
        except Exception as exc:
            logger.warning("Skipped HTML-to-PDF conversion: %s", exc)
