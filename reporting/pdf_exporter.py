"""Headless Chromium/Edge HTML-to-PDF exporter."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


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
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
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
