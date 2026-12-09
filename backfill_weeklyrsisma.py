"""
backfill_weeklyrsisma.py
------------------------------------------------------------------
Rebuild past Weekly RSI-SMA scans from the cached price history -- kept
separate from backfill.py (CIP/GFS/AGFS) so re-running one never regenerates
the other's history under whatever rule happens to be current at the time.
Weekly RSI-SMA needs this backfill for a reason the other newer screeners
(POS-HM, Super Momentum, Swing Blast, Swing Blast Lenient) don't: its whole
point is a weekly consistency rollup (build_portal.py), which needs several
days of history before it can show even one completed week -- without this,
it would take a full trading week of live runs to demonstrate anything.

Same convention as backfill.py: for each of the last N trading days, truncate
every symbol's prices at that date and run the *current* detector on it -- no
hindsight. Files go to outputs/history/ tagged "backfill"; a later live scan
for the same date takes precedence in the portal.

Usage:  python backfill_weeklyrsisma.py [n_days=20]
------------------------------------------------------------------
"""

import os
import sys
import glob
import pandas as pd
from multiprocessing import Pool

from run_screener import OUTPUT_DIR
import history
import weeklyrsisma

CACHE = os.path.join(OUTPUT_DIR, "cache")
CAP_CACHE = os.path.join(OUTPUT_DIR, "market_caps.csv")


def _cap_of():
    if not os.path.exists(CAP_CACHE):
        return {}
    df = pd.read_csv(CAP_CACHE)
    return dict(zip(df["symbol"], df["cap"]))


def one(args):
    symbol, dates, cap = args
    df = pd.read_pickle(os.path.join(CACHE, f"{symbol}.pkl"))
    out = {}
    for d in dates:
        sub = df.loc[: pd.Timestamp(d) + pd.Timedelta(hours=23)]
        if len(sub) < 100 or sub.index[-1].date() != d:      # symbol not trading that day
            continue
        row = weeklyrsisma.scan_row(symbol, sub, cap)
        if row:
            out[d] = row
    return out


def main(n_days=20):
    files = sorted(glob.glob(os.path.join(CACHE, "*.pkl")))
    symbols = [os.path.basename(f)[:-4] for f in files]
    cap_of = _cap_of()
    ref = pd.read_pickle(os.path.join(CACHE, "RELIANCE.pkl"))
    dates = [d.date() for d in ref.index[-n_days:]]
    print(f"Backfilling {len(dates)} Weekly RSI-SMA scans ({dates[0]} .. {dates[-1]}) for {len(symbols)} symbols")
    by_date = {d: [] for d in dates}
    with Pool() as pool:
        args = [(s, dates, cap_of.get(s)) for s in symbols]
        for i, res in enumerate(pool.imap_unordered(one, args, chunksize=4)):
            for d, row in res.items():
                by_date[d].append(row)
            if i % 100 == 0:
                print(f"  {i + 1}/{len(symbols)}", flush=True)
    for d in dates:
        p = history.save_scan(by_date[d], d, "backfill", run_stamp="000000", prefix="weeklyrsisma")
        print(f"  {d}: {len(by_date[d])} Weekly RSI-SMA -> {os.path.basename(p)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
