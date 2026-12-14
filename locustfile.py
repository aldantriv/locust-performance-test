"""Locust load test scenario migrated from reference/triv-web-stress-test.jmx."""

import argparse
import math

from flask import jsonify, request
from locust import HttpUser, events, task

from report_builder import install_reporting

install_reporting(events)

USER_AGENT = "Apache-JMeter-Authorized-Performance-Test"

# Field name in parsed_options / Web UI form -> (CLI flag, allow_zero)
CUSTOM_PARAMS = {
    "think_time": ("--think-time", True),
    "connect_timeout": ("--connect-timeout", False),
    "response_timeout": ("--response-timeout", False),
}


def parse_seconds(raw, flag_name: str, allow_zero: bool) -> float:
    """Parse and validate a numeric duration in seconds, rejecting text, empty values, NaN, and infinity."""
    if isinstance(raw, bool) or raw is None or not str(raw).strip():
        raise ValueError(f"{flag_name} must be a valid finite number.")

    try:
        value = float(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"{flag_name} must be a valid number (got {raw!r}).") from exc

    if not math.isfinite(value):
        raise ValueError(f"{flag_name} must not be NaN or infinity.")
    if allow_zero and value < 0:
        raise ValueError(f"{flag_name} must be >= 0.")
    if not allow_zero and value <= 0:
        raise ValueError(f"{flag_name} must be > 0.")

    return 0.0 if value == 0 else value


def cli_type(flag_name: str, allow_zero: bool):
    def _parse(raw: str) -> float:
        try:
            return parse_seconds(raw, flag_name, allow_zero)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc

    return _parse


@events.init_command_line_parser.add_listener
def register_custom_args(parser) -> None:
    parser.add_argument(
        "--think-time",
        type=cli_type("--think-time", allow_zero=True),
        default=1.0,
        help="Delay in seconds before every request, including the first request (default: 1).",
    )
    parser.add_argument(
        "--connect-timeout",
        type=cli_type("--connect-timeout", allow_zero=False),
        default=5.0,
        help="TCP connection timeout in seconds (default: 5).",
    )
    parser.add_argument(
        "--response-timeout",
        type=cli_type("--response-timeout", allow_zero=False),
        default=10.0,
        help="HTTP response read timeout in seconds (default: 10).",
    )


@events.init.add_listener
def register_web_validation(environment, **_kwargs) -> None:
    if not environment.web_ui:
        return

    # Locust does not invoke argparse type validators for Web UI POST /swarm form submissions.
    @environment.web_ui.app.before_request
    def validate_swarm_form():
        if request.method != "POST" or not request.path.rstrip("/").endswith("/swarm"):
            return None

        for field, (flag_name, allow_zero) in CUSTOM_PARAMS.items():
            if field in request.form:
                try:
                    parse_seconds(request.form[field], flag_name, allow_zero)
                except ValueError as exc:
                    return jsonify({"success": False, "message": str(exc)}), 400
        return None


class HomepageUser(HttpUser):
    """Virtual user equivalent to the JMeter Thread Group: continuously requests GET /."""

    def wait_time(self) -> float:
        return float(self.environment.parsed_options.think_time)

    def on_start(self) -> None:
        self.client.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Connection": "keep-alive",
            }
        )
        self.client.cookies.clear()
        # Match JMeter's ThreadGroup-level ConstantTimer by waiting before the first request as well.
        self.wait()

    @task
    def homepage(self) -> None:
        opts = self.environment.parsed_options
        timeout = (float(opts.connect_timeout), float(opts.response_timeout))

        # The source JMX has no Cookie Manager, so cookies are cleared on every iteration.
        self.client.cookies.clear()
        try:
            self.client.get("/", name="GET Homepage", allow_redirects=True, timeout=timeout)
        finally:
            self.client.cookies.clear()
