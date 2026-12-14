#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

PYTHON_BIN=""
for candidate in python3.12 python3.13 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 \
        && "$candidate" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v "$candidate")"
        break
    fi
done

if [[ -z "$PYTHON_BIN" ]]; then
    echo "Error: Python 3.11+ was not found. Please install Python 3.12 first (e.g., brew install python@3.12)." >&2
    exit 1
fi

INSTALLED_LOCUST="$("$PYTHON_BIN" -c 'import importlib.metadata as m; print(m.version("locust"))' 2>/dev/null || true)"
if [[ "$INSTALLED_LOCUST" != "2.47.0" ]]; then
    echo "Installing locust==2.47.0 globally for $PYTHON_BIN ..."
    "$PYTHON_BIN" -m pip install -r requirements.txt \
        || "$PYTHON_BIN" -m pip install --user -r requirements.txt \
        || "$PYTHON_BIN" -m pip install --user --break-system-packages -r requirements.txt
fi

echo "Starting Locust Web UI at http://127.0.0.1:8089"
echo "No traffic will be sent until you click Start in the browser."
exec "$PYTHON_BIN" -m locust
