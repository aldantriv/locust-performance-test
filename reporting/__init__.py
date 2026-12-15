"""Modular reporting package for Locust (HTML, PDF, SLA quality gate, and insights)."""

from .integration import build_html_report, build_report_data, install_reporting
from .pdf_exporter import convert_html_to_pdf, find_chromium_binary

__all__ = [
    "build_html_report",
    "build_report_data",
    "convert_html_to_pdf",
    "find_chromium_binary",
    "install_reporting",
]
