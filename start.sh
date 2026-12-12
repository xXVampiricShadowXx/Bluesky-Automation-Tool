#!/usr/bin/env bash
# macOS / Linux launcher: creates the virtual environment, installs dependencies,
# then runs the app and restarts it after unexpected exits (mirrors run_bot.ps1).
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
    if command -v python3.11 >/dev/null 2>&1; then
        venv_python=python3.11
    elif command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
        venv_python=python3
    else
        echo "Python 3.11 or newer is required. Install python3.11 or make python3 point to Python 3.11+, then run this again." >&2
        exit 1
    fi
    "$venv_python" -m venv .venv || { echo "Could not create the Python environment. Check your Python installation and try again."; exit 1; }
fi
if ! .venv/bin/python -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
    echo "Python 3.11 or newer is required. Recreate .venv with a supported Python version, then run this again." >&2
    exit 1
fi
if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env. Connect your account from the dashboard when you are ready."
fi
.venv/bin/python -m pip install --quiet -r requirements.txt

mkdir -p logs
echo "Open the dashboard address printed below. Press Ctrl+C to stop."

delay=5
while true; do
    started=$(date +%s)
    set +e
    .venv/bin/python -X utf8 -u app.py 2>&1 | tee -a "logs/bot-$(date +%F).log"
    code=${PIPESTATUS[0]}
    set -e
    case "$code" in
        10) echo "Another copy of the app is already running."; exit 0 ;;
        2) echo "Settings problem (see above). Fix .env and start again."; exit 2 ;;
        0|130|143) exit 0 ;;
    esac
    if [ $(( $(date +%s) - started )) -ge 600 ]; then delay=5; fi
    echo "App exited (code $code). Restarting in ${delay}s..."
    sleep "$delay"
    delay=$(( delay * 2 > 300 ? 300 : delay * 2 ))
done
