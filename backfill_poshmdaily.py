"""
backfill_poshmdaily.py
------------------------------------------------------------------
Rebuild past POS-HM Daily scans from the cached price history -- kept
separate from backfill.py/backfill_weeklyrsisma.py so re-running one never
regenerates another's history under whatever rule happens to be current
at the time (same reasoning as backfill_weeklyrsisma.py's own docstring).

POS-HM Daily needs a LONGER backfill than Weekly RSI-SMA's did (20 days):
its whole point is a weekly AND monthly consistency rollup
(build_portal.py), and the monthly one needs several real calendar months
of daily scans behind it before it can show anything -- a few weeks isn't
enough. Default here is ~130 trading days, roughly 6 months.

Same convention as the other backfill scripts: for each of the last N
trading days, truncate every symbol's prices at that date and run the
*current* detector on it -- no hindsight. Files go to outputs/history/
tagged "backfill"; a later live scan for the same date takes precedence
in the portal.

Usage:  python backfill_poshmdaily.py [n_days=130]
------------------------------------------------------------------
"""

import os
import sys
import glob
import pandas as pd
from multiprocessing import Pool

from run_screener import OUTPUT_DIR
import history
import poshmdaily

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
        if len(sub) < 250 or sub.index[-1].date() != d:      # symbol not trading that day; 250 bars so CCI(200) is valid
            continue
        row = poshmdaily.scan_row(symbol, sub, cap)
        if row:
            out[d] = row
    return out


def main(n_days=130):
    files = sorted(glob.glob(os.path.join(CACHE, "*.pkl")))
    symbols = [os.path.basename(f)[:-4] for f in files]
    cap_of = _cap_of()
    ref = pd.read_pickle(os.path.join(CACHE, "RELIANCE.pkl"))
    dates = [d.date() for d in ref.index[-n_days:]]
    print(f"Backfilling {len(dates)} POS-HM Daily scans ({dates[0]} .. {dates[-1]}) for {len(symbols)} symbols")
    by_date = {d: [] for d in dates}
    with Pool() as pool:
        args = [(s, dates, cap_of.get(s)) for s in symbols]
        for i, res in enumerate(pool.imap_unordered(one, args, chunksize=4)):
            for d, row in res.items():
                by_date[d].append(row)
            if i % 100 == 0:
                print(f"  {i + 1}/{len(symbols)}", flush=True)
    for d in dates:
        p = history.save_scan(by_date[d], d, "backfill", run_stamp="000000", prefix="poshmdaily")
        print(f"  {d}: {len(by_date[d])} POS-HM Daily -> {os.path.basename(p)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 130)
