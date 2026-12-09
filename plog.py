"""
plog.py
------------------------------------------------------------------
Shared logging for the PolarityDesk pipeline.

Importing this module (every daily-chain script does) sets up:
  * console output on stdout -- so the existing cron_*.log files keep
    capturing everything exactly as before;
  * a per-run log file: outputs/logs/<script>_<run_id>.log
  * a RUN START line on import and a RUN END line at exit, with the
    wall-clock duration and status (OK / FAILED).

run_id comes from the POLARITY_RUN_ID env var if set (cron_runner.py sets
it, so every step of one cron chain shares an id), otherwise it is the
start timestamp. Child processes inherit it through the environment.

Usage in a module:
    import plog
    log = plog.get("dhan")          # logger "polarity.dhan"
    log.info("...")
------------------------------------------------------------------
"""

import atexit
import datetime as dt
import logging
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "outputs", "logs")
RUN_ID_ENV = "POLARITY_RUN_ID"

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_root = logging.getLogger("polarity")
_started = time.monotonic()
_failed = False
_script = None


def _setup():
    global _script
    if _root.handlers:
        return
    _script = os.path.splitext(os.path.basename(sys.argv[0] or "interactive"))[0] or "interactive"
    run_id = os.environ.get(RUN_ID_ENV) or dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    os.environ[RUN_ID_ENV] = run_id   # children launched from here inherit the same id
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, f"{_script}_{run_id}.log")

    fmt = logging.Formatter(_FORMAT, "%Y-%m-%d %H:%M:%S")
    _root.setLevel(logging.INFO)
    _root.propagate = False
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    filehandler = logging.FileHandler(path, encoding="utf-8")
    filehandler.setFormatter(fmt)
    _root.addHandler(console)
    _root.addHandler(filehandler)

    _root.info("RUN START script=%s run_id=%s python=%s log=%s",
               _script, run_id, sys.version.split()[0], path)
    atexit.register(_run_end)


def _run_end():
    status = "FAILED" if _failed else "OK"
    _root.info("RUN END script=%s run_id=%s status=%s duration=%.1fs",
               _script, os.environ.get(RUN_ID_ENV), status, time.monotonic() - _started)


# Uncaught exceptions and sys.exit(<non-zero or message>) both mark the run FAILED.
_orig_excepthook = sys.excepthook
_orig_exit = sys.exit


def _excepthook(exc_type, exc, tb):
    global _failed
    _failed = True
    if _root.handlers:
        _root.error("Uncaught %s: %s", exc_type.__name__, exc, exc_info=(exc_type, exc, tb))
    _orig_excepthook(exc_type, exc, tb)


def _exit(code=None):
    global _failed
    if code not in (None, 0):
        _failed = True
        if isinstance(code, str) and _root.handlers:
            _root.error("Exit: %s", code)
    _orig_exit(code)


sys.excepthook = _excepthook
sys.exit = _exit


def get(name: str) -> logging.Logger:
    """Child logger 'polarity.<name>'. Sets up the run's log files on first use."""
    _setup()
    return logging.getLogger(f"polarity.{name}")


_setup()
