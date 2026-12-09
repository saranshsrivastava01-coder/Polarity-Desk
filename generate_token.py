"""
generate_token.py
------------------------------------------------------------------
Generates a fresh Dhan access token using their officially documented
TOTP endpoint -- no browser login required, so this can run fully
unattended on a schedule (e.g. once every morning via cron), unlike
Kite's interactive-only flow.

Prerequisites (one-time, on web.dhan.co):
  1. My Profile > Access DhanHQ APIs > Setup TOTP -- scan the QR with
     an authenticator app; the same shared secret it gives you is what
     goes in DHAN_TOTP_SECRET below (most authenticator apps let you
     view/export the raw secret, not just the QR).
  2. Note your Client ID and trading PIN.

Environment variables required:
  DHAN_CLIENT_ID    - your Dhan client ID
  DHAN_PIN          - your 6-digit Dhan trading PIN
  DHAN_TOTP_SECRET  - the TOTP shared secret from step 1

Treat DHAN_PIN and DHAN_TOTP_SECRET with the same care as a password --
env vars only, never hardcoded or logged.
------------------------------------------------------------------
"""

import os
import sys
import json
import time
import requests
import pyotp

from dhan_helper import wait_for_network
import plog

log = plog.get("token")

ATTEMPTS = 4          # Dhan sometimes answers 200 with no token, most often to a request made seconds after
RETRY_GAP_S = 180     # another; one a few minutes later has worked every time, so space retries ~3 minutes

CLIENT_ID = os.environ.get("DHAN_CLIENT_ID", "")
PIN = os.environ.get("DHAN_PIN", "")
TOTP_SECRET = os.environ.get("DHAN_TOTP_SECRET", "")
TOKEN_FILE = os.path.join(os.path.dirname(__file__), "access_token.json")

if not all([CLIENT_ID, PIN, TOTP_SECRET]):
    sys.exit("Set DHAN_CLIENT_ID, DHAN_PIN and DHAN_TOTP_SECRET first.")

# Wait for real connectivity first (matters right after an unattended overnight
# wake) so the TOTP code below is generated -- and used -- within its ~30s
# validity window, instead of going stale while stuck waiting on a stalled call.
wait_for_network()


def request_token():
    """One attempt with a freshly generated TOTP code. Returns (HTTP status, Dhan's JSON reply as a dict)."""
    resp = requests.post(
        "https://auth.dhan.co/app/generateAccessToken",
        params={"dhanClientId": CLIENT_ID, "pin": PIN, "totp": pyotp.TOTP(TOTP_SECRET).now()},
        timeout=15,
    )
    if resp.status_code != 200:
        log.error("Dhan token endpoint: HTTP %s: %s", resp.status_code, resp.text[:200])
    resp.raise_for_status()
    return resp.status_code, resp.json()


for attempt in range(1, ATTEMPTS + 1):
    t = time.monotonic()
    log.info("token attempt %d/%d: requesting access token from Dhan", attempt, ATTEMPTS)
    try:
        status, data = request_token()
        reason = None if "accessToken" in data else \
            {k: ("<redacted>" if "token" in k.lower() else v) for k, v in data.items()}   # never log a token
        if reason is None:
            log.info("token attempt %d/%d: HTTP %s in %.2fs, token received", attempt, ATTEMPTS, status,
                     time.monotonic() - t)
    except (requests.RequestException, ValueError) as e:
        reason = repr(e)
        log.error("token attempt %d/%d: request failed after %.2fs: %s", attempt, ATTEMPTS,
                  time.monotonic() - t, reason)
    if reason is None:
        break
    log.warning("token attempt %d/%d: no token from Dhan: %s", attempt, ATTEMPTS, reason)
    if attempt < ATTEMPTS:
        log.info("retrying in %ds", RETRY_GAP_S)
        time.sleep(RETRY_GAP_S)
else:
    # the previous access_token.json is left untouched -- only a successful reply overwrites it
    sys.exit(f"No token after {ATTEMPTS} attempts; {TOKEN_FILE} unchanged.")

with open(TOKEN_FILE, "w") as f:
    json.dump({"accessToken": data["accessToken"], "expiryTime": data["expiryTime"]}, f)

log.info("Token saved to %s, valid until %s", TOKEN_FILE, data["expiryTime"])
