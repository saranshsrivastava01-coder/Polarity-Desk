"""
cron_runner.py
------------------------------------------------------------------
Cron entry point (replaces chaining generate_token/run_screener/build_portal
directly): runs the full daily chain at 8:00 AM. Dhan support confirmed
their own EOD data pipeline finishes around 8:30 AM some mornings, so an
8:00 AM run can occasionally hit partially-published data -- many symbols
failing with 400 errors from run_screener.py (each one already caught and
skipped there; this just counts how many).

If that happens (more than FAIL_THRESHOLD per-symbol errors, or a step
outright fails), this waits until 8:30 AM and retries the whole chain
once. Exactly one retry, at that fixed clock time -- not a general retry
loop, since that's what Dhan told us their own schedule is.

Each step still logs to its usual file (cron_token.log, cron_screener.log,
build_portal.log) exactly as before; this script's own narration (which
attempt ran, whether a retry was needed, the final outcome) goes to
cron_runner.log.
------------------------------------------------------------------
"""

import os
import subprocess
import sys
import datetime as dt
import time

import plog

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "StockScreen", "bin", "python")
OUTPUT_DIR = os.path.join(HERE, "outputs")
FAIL_THRESHOLD = 10   # more per-symbol errors than this -> treat the run as bad, worth retrying
RETRY_AT = (8, 30)    # hour, minute -- matches Dhan's stated pipeline completion time
SYMBOL_FAIL_MARKER = "SYMBOL FAILED"   # run_screener.py logs one of these per ticker whose Dhan fetch failed

_log = plog.get("cron")


def log(msg):
    _log.info(msg)


def run_step(args, log_file):
    """Runs one step, appending its combined stdout+stderr to log_file. Returns (returncode, stdout)."""
    t = time.monotonic()
    log(f"step start: {args[0]}")
    proc = subprocess.run([PY] + args, cwd=HERE, capture_output=True, text=True)
    with open(log_file, "a") as f:
        f.write(proc.stdout)
        f.write(proc.stderr)
    log(f"step done: {args[0]} returncode={proc.returncode} in {time.monotonic() - t:.1f}s "
        f"(output appended to {os.path.basename(log_file)})")
    return proc.returncode, proc.stdout


def run_chain(attempt: int):
    """generate_token -> run_screener -> build_portal. Returns (ok, n_symbol_errors)."""
    # each attempt gets its own run id, so its per-script log files don't mix with the other attempt's
    base = os.environ.get(plog.RUN_ID_ENV, "cron")
    os.environ[plog.RUN_ID_ENV] = f"{base}_attempt{attempt}"
    log(f"chain attempt {attempt} (run_id {os.environ[plog.RUN_ID_ENV]})")

    rc, _ = run_step(["generate_token.py"], os.path.join(OUTPUT_DIR, "cron_token.log"))
    if rc != 0:
        log("generate_token.py failed.")
        return False, None

    rc, out = run_step(["run_screener.py"], os.path.join(OUTPUT_DIR, "cron_screener.log"))
    n_errors = out.count(SYMBOL_FAIL_MARKER)
    if rc != 0:
        log(f"run_screener.py failed (returncode {rc}, {n_errors} symbol errors logged before it did).")
        return False, n_errors
    log(f"run_screener.py finished: {n_errors} per-symbol errors.")

    rc, _ = run_step(["build_portal.py"], os.path.join(OUTPUT_DIR, "build_portal.log"))
    if rc != 0:
        log("build_portal.py failed.")
        return False, n_errors

    return True, n_errors


def main():
    log("Starting 8:00 AM run.")
    ok, n_errors = run_chain(1)
    if ok and n_errors is not None and n_errors <= FAIL_THRESHOLD:
        log(f"8:00 AM run looks clean ({n_errors} symbol errors, threshold {FAIL_THRESHOLD}). Done.")
        return

    log(f"8:00 AM run looks bad (ok={ok}, symbol errors={n_errors}, threshold {FAIL_THRESHOLD}). "
        f"Waiting for {RETRY_AT[0]}:{RETRY_AT[1]:02d} AM to retry once.")
    now = dt.datetime.now()
    target = now.replace(hour=RETRY_AT[0], minute=RETRY_AT[1], second=0, microsecond=0)
    if target > now:
        time.sleep((target - now).total_seconds())

    log(f"Retrying at {RETRY_AT[0]}:{RETRY_AT[1]:02d} AM.")
    ok2, n_errors2 = run_chain(2)
    if ok2 and n_errors2 is not None and n_errors2 <= FAIL_THRESHOLD:
        log(f"Retry looks clean ({n_errors2} symbol errors). Done.")
    else:
        log(f"Retry ALSO looks bad (ok={ok2}, symbol errors={n_errors2}). "
            f"No further retries -- portal.html reflects whatever this retry produced; check manually.")


if __name__ == "__main__":
    main()
