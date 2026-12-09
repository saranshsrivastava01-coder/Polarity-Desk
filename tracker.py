"""
tracker.py
------------------------------------------------------------------
Day-by-day performance log for every screener's picks: CIP, GFS/AGFS
and POS-HM alike. The first day a signal appears, it starts being
tracked; from then on, every day this runs, one row is appended with
that day's close and the % move since the signal's own close -- for a
fixed window of trading days (TRACK_DAYS below), same convention as
backtest.py / backtest_momentum.py's fixed 5/10/20-day holding periods
-- then logging stops for that signal (its row history stays on disk).

This tracks daily even for POS-HM, a weekly screen: new POS-HM picks
only turn up roughly once a week, but once picked, price is logged
every trading day like the others.

One growing CSV per strategy: outputs/tracking/<strategy>.csv, columns:
  signal_id, symbol, <strategy-specific columns>, sign, signal_date,
  track_date, day_n, entry_close, close, pct_move

pct_move is direction-adjusted via `sign` (kept generic for any future
short-side strategy, though today CIP, GFS/AGFS and POS-HM are all
tracked buy-side only, sign = 1 -- CIP's short flips, support turning
back to resistance, are never passed in here at all).

Callers build one dict per live signal for `new_signals` (see
run_screener.py): {"signal_id", "symbol", "sign", **extra columns}.
Already-open signals need no such dict -- update() continues them by
itself from what's already on disk.
------------------------------------------------------------------
"""

import os
import pandas as pd

TRACK_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs", "tracking")
TRACK_DAYS = {"cip": 20, "mom": 20, "poshm": 60, "poshmdaily": 20, "supermom": 20, "swingblast": 20,
              "momburstlenient": 20, "weeklyrsisma": 60}   # trading days kept per signal (POS-HM/Weekly
              # RSI-SMA: ~12 weeks, both weekly-persistent screens; POS-HM Daily tracks like its
              # day-scoped siblings, since it's a daily-basis condition, not a weekly one)
META_COLS = {  # columns beyond the common ones, per strategy
    "cip": ["timeframe", "flip", "score", "vol_confirmed"],
    "mom": ["strategy"],
    "poshm": ["cap"],
    "poshmdaily": ["cap"],
    "supermom": ["cap"],
    "swingblast": ["cap"],
    "momburstlenient": ["cap"],
    "weeklyrsisma": ["cap"],
}
COMMON_COLS = ["signal_id", "symbol", "sign", "signal_date", "track_date", "day_n",
               "entry_close", "close", "pct_move"]


def _path(strategy: str) -> str:
    os.makedirs(TRACK_DIR, exist_ok=True)
    return os.path.join(TRACK_DIR, f"{strategy}.csv")


def update(strategy: str, new_signals: list, today, close_of: dict) -> str:
    """
    new_signals: signals appearing for the first time today -- [{"signal_id", "symbol",
                 "sign", ...meta}]. Signals already being tracked don't need to be passed;
                 they're found and continued from what's already on disk.
    today:       date of today's scan (a date, not a datetime).
    close_of:    symbol -> today's close.
    Returns the tracker file path. Safe to call more than once on the same day (no duplicate
    rows); safe to call with an empty new_signals list (just advances already-open signals).
    """
    path = _path(strategy)
    window = TRACK_DAYS[strategy]
    cols = COMMON_COLS + META_COLS[strategy]
    existing = pd.read_csv(path) if os.path.exists(path) else pd.DataFrame(columns=cols)
    for c in cols:                              # schema migration: a META_COLS addition means older rows
        if c not in existing.columns:           # on disk predate that column -- backfill it as missing,
            existing[c] = None                  # not absent, so continuing an open signal below can't KeyError
    known_ids = set(existing["signal_id"]) if not existing.empty else set()
    today_iso = today.isoformat()

    new_rows = []
    for s in new_signals:
        sid = s["signal_id"]
        if sid in known_ids:
            continue                                # already tracked from an earlier day
        px = close_of.get(s["symbol"])
        if px is None:
            continue
        row = {"signal_id": sid, "symbol": s["symbol"], "sign": s["sign"],
               "signal_date": today_iso, "track_date": today_iso,
               "day_n": 0, "entry_close": round(px, 2), "close": round(px, 2), "pct_move": 0.0}
        row.update({c: s.get(c) for c in META_COLS[strategy]})
        new_rows.append(row)
        known_ids.add(sid)                          # guard against duplicate ids within new_signals itself

    if not existing.empty:
        last_per_id = existing.sort_values("day_n").groupby("signal_id").last()
        for sid, row in last_per_id.iterrows():
            if int(row.day_n) >= window or row.track_date == today_iso:
                continue                             # window elapsed, or already logged today
            px = close_of.get(row.symbol)
            if px is None:
                continue
            pct = row.sign * (px / row.entry_close - 1)
            base = {c: row[c] for c in cols if c not in ("signal_id", "track_date", "day_n", "close", "pct_move")}
            new_rows.append({"signal_id": sid, **base, "track_date": today_iso,
                              "day_n": int(row.day_n) + 1, "close": round(px, 2), "pct_move": round(pct, 4)})

    if not new_rows:
        return path
    out = pd.concat([existing, pd.DataFrame(new_rows, columns=cols)], ignore_index=True)
    out.to_csv(path, index=False)
    return path
