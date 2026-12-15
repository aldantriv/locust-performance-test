"""Automated self-check suite for the JMeter-to-Locust migration using a local 127.0.0.1 dummy server."""

import csv
import io
import json
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_UA = "Apache-JMeter-Authorized-Performance-Test"


class DummyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), DummyHandler)
        self.lock = threading.Lock()
        self.mode = "ok"
        self.epoch = 0
        self.seq = 0
        self.records: list[dict] = []

    def reset(self, mode: str) -> None:
        with self.lock:
            self.mode = mode
            self.epoch += 1
            self.seq = 0
            self.records.clear()

    def snapshot(self) -> list[dict]:
        with self.lock:
            return list(self.records)

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], OSError):
            return
        super().handle_error(request, client_address)


class DummyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:
        return

    def _reply(self, code: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        arrived = time.monotonic()
        srv: DummyServer = self.server  # type: ignore[assignment]
        with srv.lock:
            epoch, mode, srv.seq = srv.epoch, srv.mode, srv.seq + 1
            seq = srv.seq

        req_headers = {k.lower(): v for k, v in self.headers.items()}
        try:
            if mode == "302" and self.path == "/":
                self._reply(302, headers={"Location": "/home", "Set-Cookie": f"sid={seq}; Path=/"})
            elif mode == "503":
                self._reply(503, b"Service Unavailable")
            elif mode == "timeout":
                deadline = time.monotonic() + 1.2
                while time.monotonic() < deadline and srv.epoch == epoch:
                    time.sleep(0.05)
                self._reply(200, b"Slow OK")
            else:
                self._reply(200, b"Homepage OK", headers={"Set-Cookie": f"sid={seq}; Path=/"})
        except OSError:
            pass
        finally:
            with srv.lock:
                if srv.epoch == epoch:
                    srv.records.append(
                        {
                            "arrived": arrived,
                            "done": time.monotonic(),
                            "path": self.path,
                            "headers": req_headers,
                        }
                    )


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_locust(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "locust", *args],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def http_call_raw(url: str, method: str = "GET", form: dict | None = None) -> tuple[int, dict[str, str], bytes]:
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    headers = {"Content-Type": "application/x-www-form-urlencoded"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as err:
        hdrs = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        return err.code, hdrs, err.read()


def http_call(url: str, method: str = "GET", form: dict | None = None) -> tuple[int, dict[str, str], str]:
    code, hdrs, raw = http_call_raw(url, method, form)
    return code, hdrs, raw.decode("utf-8", "replace")


def verify_reports(prefix: Path, html_file: Path) -> dict[str, str]:
    stats_csv = prefix.with_name(f"{prefix.name}_stats.csv")
    failures_csv = prefix.with_name(f"{prefix.name}_failures.csv")
    pdf_file = html_file.with_suffix(".pdf")
    for path in (stats_csv, failures_csv, html_file, pdf_file):
        assert path.is_file() and path.stat().st_size > 0, f"Missing or empty report file: {path}"
    html_text = html_file.read_text(encoding="utf-8", errors="replace")
    assert "<html" in html_text.lower() and "Executive Summary" in html_text
    assert "Concurrent Users Over Time" in html_text and "SLA:" in html_text
    assert pdf_file.read_bytes().startswith(b"%PDF-"), f"Invalid PDF file header: {pdf_file}"

    with stats_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        if row.get("Name") == "GET Homepage":
            return row
    raise AssertionError(f"'GET Homepage' row not found in {stats_csv}")


def test_cli_validation(host: str, server: DummyServer) -> None:
    print("[1/5] Verifying CLI rejects invalid parameters before load begins...")
    for bad_args in (["--think-time", "-1"], ["--think-time", "nan"], ["--connect-timeout", "0"], ["--response-timeout", "abc"]):
        server.reset("ok")
        res = run_locust("--headless", "--host", host, "--users", "1", "--spawn-rate", "1", "--run-time", "1s", *bad_args)
        assert res.returncode != 0, f"Expected CLI failure for {bad_args}"
        assert len(server.snapshot()) == 0, f"Expected 0 requests sent for {bad_args}"


def test_headless_cases(host: str, server: DummyServer, tmp: Path) -> None:
    print("[2/5] Verifying headless 302 redirect, headers, cookie isolation, think time, and CSV/HTML/PDF reports...")
    server.reset("302")
    think = 0.45
    res = run_locust(
        "--headless", "--host", host, "--users", "1", "--spawn-rate", "1", "--run-time", "4s",
        "--think-time", str(think), "--connect-timeout", "3", "--response-timeout", "3",
        "--csv", str(tmp / "ok302"), "--html", str(tmp / "ok302.html"),
    )
    assert res.returncode == 0, f"Expected exit code 0 for 302 redirect:\n{res.stderr}"
    row = verify_reports(tmp / "ok302", tmp / "ok302.html")
    assert int(row["Request Count"]) >= 2 and int(row["Failure Count"]) == 0

    reqs = server.snapshot()
    roots = [r for r in reqs if r["path"] == "/"]
    homes = [r for r in reqs if r["path"] == "/home"]
    assert len(roots) >= 2 and len(homes) >= 2
    for r in reqs:
        assert r["headers"].get("user-agent") == EXPECTED_UA
        assert "keep-alive" in r["headers"].get("connection", "").lower()
    for r in roots:
        assert "cookie" not in r["headers"], f"Cookies persisted across iterations: {r['headers']}"
    for i in range(min(len(homes), len(roots) - 1)):
        gap = roots[i + 1]["arrived"] - homes[i]["done"]
        assert think * 0.8 <= gap <= think + 0.6, f"Inter-request delay outside think-time bounds: {gap:.3f}s"

    print("[3/5] Verifying headless HTTP 503 failure returns nonzero exit code and generates reports...")
    server.reset("503")
    res = run_locust(
        "--headless", "--host", host, "--users", "1", "--spawn-rate", "1", "--run-time", "4s",
        "--think-time", "0.15", "--csv", str(tmp / "err503"), "--html", str(tmp / "err503.html"),
    )
    assert res.returncode != 0
    assert int(verify_reports(tmp / "err503", tmp / "err503.html")["Failure Count"]) >= 1

    print("[4/5] Verifying headless read timeout returns nonzero exit code and generates reports...")
    server.reset("timeout")
    res = run_locust(
        "--headless", "--host", host, "--users", "1", "--spawn-rate", "1", "--run-time", "4s",
        "--think-time", "0.1", "--connect-timeout", "2", "--response-timeout", "0.25",
        "--csv", str(tmp / "timeout"), "--html", str(tmp / "timeout.html"),
    )
    assert res.returncode != 0
    assert int(verify_reports(tmp / "timeout", tmp / "timeout.html")["Failure Count"]) >= 1


def test_web_ui(host: str, server: DummyServer) -> None:
    print("[5/5] Verifying Web UI custom fields, validation, initial think time, auto-stop, restart, manual stop, and CSV/HTML/PDF downloads...")
    server.reset("ok")
    ui_url = f"http://127.0.0.1:{free_port()}"
    port = ui_url.rsplit(":", 1)[1]
    proc = subprocess.Popen(
        [sys.executable, "-m", "locust", "--web-host", "127.0.0.1", "--web-port", port, "--host", host],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        html = ""
        for _ in range(60):
            try:
                code, _, body = http_call(f"{ui_url}/")
                if code == 200:
                    html = body
                    break
            except OSError:
                time.sleep(0.15)
        assert html, "Web UI failed to start"
        assert len(server.snapshot()) == 0, "Web UI must not send requests before Start is clicked"

        match = re.search(r"window\.templateArgs\s*=\s*(\{.*?\})\s*</script>", html, re.DOTALL)
        assert match, "window.templateArgs not found in Web UI index page"
        extra = json.loads(match.group(1)).get("extra_options", {})
        assert {"think_time", "connect_timeout", "response_timeout"} <= set(extra)

        base_form = {
            "user_count": "1", "spawn_rate": "1", "host": host, "run_time": "2s",
            "think_time": "1", "connect_timeout": "2", "response_timeout": "3",
        }
        for bad in (
            {"think_time": "-1"}, {"think_time": "nan"}, {"think_time": "abc"}, {"think_time": ""},
            {"connect_timeout": "0"}, {"connect_timeout": "inf"}, {"response_timeout": "-2"},
        ):
            code, _, body = http_call(f"{ui_url}/swarm", "POST", {**base_form, **bad})
            assert code == 400 and json.loads(body).get("success") is False, f"Invalid input was accepted: {bad}"
        assert len(server.snapshot()) == 0

        # Start a valid run: confirm initial think-time delay before first request and automatic stop after run_time.
        server.reset("ok")
        started_at = time.monotonic()
        code, _, body = http_call(f"{ui_url}/swarm", "POST", {**base_form, "think_time": "0.6"})
        assert code == 200 and json.loads(body).get("success") is True

        while not server.snapshot() and time.monotonic() - started_at < 5:
            time.sleep(0.05)
        assert server.snapshot(), "No requests arrived after valid POST /swarm"
        assert server.snapshot()[0]["arrived"] - started_at >= 0.48, "Initial think-time delay was not applied before first request"

        state = ""
        for _ in range(40):
            _, _, stats_body = http_call(f"{ui_url}/stats/requests")
            state = json.loads(stats_body).get("state", "")
            if state == "stopped":
                break
            time.sleep(0.15)
        assert state == "stopped", f"Run did not stop automatically after run_time expired (state={state})"
        after_stop = len(server.snapshot())

        # Restart and stop manually
        code, _, _ = http_call(f"{ui_url}/swarm", "POST", {**base_form, "run_time": "30s", "think_time": "0.2"})
        assert code == 200
        for _ in range(40):
            if len(server.snapshot()) > after_stop:
                break
            time.sleep(0.1)
        assert len(server.snapshot()) > after_stop, "Restarted run did not send new requests"

        stop_code, _, _ = http_call(f"{ui_url}/stop", "POST")
        assert stop_code == 200
        for _ in range(30):
            _, _, stats_body = http_call(f"{ui_url}/stats/requests")
            if json.loads(stats_body).get("state") == "stopped":
                break
            time.sleep(0.1)

        # Download HTML, PDF, and CSV reports
        h_code, h_hdr, h_body = http_call(f"{ui_url}/stats/report?download=1")
        assert h_code == 200 and "attachment" in h_hdr.get("content-disposition", "").lower()
        assert "GET Homepage" in h_body and "Executive Summary" in h_body

        p_code, p_hdr, p_bytes = http_call_raw(f"{ui_url}/stats/report/pdf")
        assert p_code == 200 and "application/pdf" in p_hdr.get("content-type", "").lower()
        assert "attachment" in p_hdr.get("content-disposition", "").lower() and p_bytes.startswith(b"%PDF-")

        c_code, c_hdr, c_body = http_call(f"{ui_url}/stats/requests/csv")
        assert c_code == 200 and "text/csv" in c_hdr.get("content-type", "").lower()
        assert any(r.get("Name") == "GET Homepage" for r in csv.DictReader(io.StringIO(c_body)))
        assert http_call(f"{ui_url}/stats/failures/csv")[0] == 200
        assert http_call(f"{ui_url}/exceptions/csv")[0] == 200
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        if proc.stdout:
            proc.stdout.close()


def main() -> int:
    server = DummyServer()
    host = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    print(f"Local dummy HTTP server listening at {host} (real target host is never contacted).")
    try:
        with tempfile.TemporaryDirectory(prefix="locust_check_") as tmp_dir:
            test_cli_validation(host, server)
            test_headless_cases(host, server, Path(tmp_dir))
            test_web_ui(host, server)
    finally:
        server.shutdown()
        server.server_close()

    print("ALL MIGRATION SELF-CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
