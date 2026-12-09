#!/bin/bash
# One-time setup for Polarity Desk on a Mac. Run from this folder:   bash setup.sh
# Creates the Python environment the cron job expects (./StockScreen), installs the
# exact package versions this was built with, checks your .env, and prints the cron lines.
set -e
cd "$(dirname "$0")"
DIR="$(pwd)"

PY=""
for c in python3.14 python3.13 python3.12 python3; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -z "$PY" ] && { echo "Python 3 not found. Install it first: brew install python"; exit 1; }
echo "Using $($PY --version) at $(command -v $PY)"

if [ ! -x StockScreen/bin/python ]; then
  echo "Creating Python environment in ./StockScreen ..."
  "$PY" -m venv StockScreen
fi
./StockScreen/bin/python -m pip install --upgrade pip >/dev/null
echo "Installing packages ..."
if ! ./StockScreen/bin/python -m pip install -r requirements-lock.txt; then
  echo "Pinned versions didn't install on this Python; falling back to requirements.txt (latest versions)."
  ./StockScreen/bin/python -m pip install -r requirements.txt
fi

mkdir -p outputs
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo
  echo ">> Created .env from the template. Open it and put in YOUR Dhan client ID, PIN and TOTP secret,"
  echo "   then run:  bash setup.sh   again to test the login."
  exit 0
fi
chmod 600 .env
if grep -q "your_dhan_client_id\|your_6_digit\|your_totp" .env; then
  echo ">> .env still has the placeholder values. Fill in your Dhan details, then run bash setup.sh again."
  exit 0
fi

echo
echo "Testing Dhan login (generate_token.py) ..."
( . ./.env && ./StockScreen/bin/python generate_token.py ) && echo "Login OK."

cat <<EOF

========================================================================
Setup done. Next steps (see SETUP.md for details):

1) First full run (takes ~40 minutes; keeps the Mac awake while it runs):
   cd "$DIR" && . ./.env && caffeinate -ims ./StockScreen/bin/python cron_runner.py

2) Schedule it: run  crontab -e  and paste these lines:

# Polarity Desk: 8:00 AM Mon-Sat (auto-retries once at 8:30 if the data looks bad)
0 8 * * 1-6 cd "$DIR" && . ./.env && "$DIR/StockScreen/bin/python" cron_runner.py >> "$DIR/outputs/cron_runner.log" 2>&1
# keep the Mac awake 7:59-9:29 AM for the run and a possible retry
59 7 * * 1-6 /usr/bin/caffeinate -i -t 5400

3) Open the portal:  open "$DIR/portal.html"
========================================================================
EOF
