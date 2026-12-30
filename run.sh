#!/usr/bin/env bash
# PokéStock launcher for Mac / Linux. Double-click (Mac: make executable once with: chmod +x run.sh)
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Mac: install from https://www.python.org/downloads/ then run this again."
  read -r -p "Press Enter to close"; exit 1
fi

if [ ! -d .venv ]; then
  echo "First run: setting things up, this takes a few minutes..."
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r requirements.txt
if [ "$DEMO" = "1" ]; then DB=data/demo.db; else DB=data/state.db; fi
export CONFIG=data/config.yaml STATE_DB="$DB" PORT=8787
mkdir -p data
echo
echo "PokéStock is running. Dashboard: http://localhost:8787"
echo "Keep this window open. Close it to stop monitoring."
echo
( sleep 2; open "http://localhost:8787" 2>/dev/null || xdg-open "http://localhost:8787" 2>/dev/null ) &
python -m app.main
