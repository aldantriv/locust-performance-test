"""Backwards-compatible facade and standalone HTML-to-PDF CLI for the reporting package."""

from __future__ import annotations

import sys
from pathlib import Path

from reporting import build_html_report, build_report_data, convert_html_to_pdf, find_chromium_binary, install_reporting

__all__ = [
    "build_html_report",
    "build_report_data",
    "convert_html_to_pdf",
    "find_chromium_binary",
    "install_reporting",
]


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
