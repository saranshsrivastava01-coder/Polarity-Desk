"""
backfill.py
------------------------------------------------------------------
Rebuild past scans (CIP, GFS, AGFS) from the cached price history, so trend analysis has
something to look at before daily live scans have accumulated.

For each of the last N trading days it truncates every symbol's prices at
that date and runs the *current* detector and score on it -- what a scan
run that evening would have produced, without hindsight. Files are
written to outputs/history/ tagged "backfill"; a later live scan for the
same date takes precedence in the portal.

Usage:  python backfill.py [n_days=20]

Note: re-running this after a detector's rule changes (e.g. GFS's 2026-09
rule change) regenerates its backfill-tagged history under the *new* rule,
silently changing what past scans show -- deliberately not done as a side
effect of unrelated work; see backfill_weeklyrsisma.py for a screener backfilled
independently of this file, for exactly that reason.
------------------------------------------------------------------
"""

import os
import sys
import glob
import datetime as dt
import pandas as pd
from multiprocessing import Pool

from run_screener import scan_rows, OUTPUT_DIR
import history
import momentum

CACHE = os.path.join(OUTPUT_DIR, "cache")


def one(args):
    symbol, dates = args
    df = pd.read_pickle(os.path.join(CACHE, f"{symbol}.pkl"))
    ind = momentum.indicators(df)            # causal, so one pass serves every date
    fl = momentum.flags(ind)
    out = {}
    for d in dates:
        sub = df.loc[: pd.Timestamp(d) + pd.Timedelta(hours=23)]
        if len(sub) < 100 or sub.index[-1].date() != d:      # symbol not trading that day
            continue
        out[d] = (scan_rows(symbol, sub), momentum.rows_at(symbol, ind, fl, pd.Timestamp(d)))
    return out


def main(n_days=20):
    files = sorted(glob.glob(os.path.join(CACHE, "*.pkl")))
    symbols = [os.path.basename(f)[:-4] for f in files]
    ref = pd.read_pickle(os.path.join(CACHE, "RELIANCE.pkl"))
    dates = [d.date() for d in ref.index[-n_days:]]
    print(f"Backfilling {len(dates)} scans ({dates[0]} .. {dates[-1]}) for {len(symbols)} symbols")
    by_date = {d: [] for d in dates}
    mom_by_date = {d: [] for d in dates}
    with Pool() as pool:
        for i, res in enumerate(pool.imap_unordered(one, [(s, dates) for s in symbols], chunksize=4)):
            for d, (rows, mom_rows) in res.items():
                by_date[d] += rows
                mom_by_date[d] += mom_rows
            if i % 100 == 0:
                print(f"  {i + 1}/{len(symbols)}", flush=True)
    for d in dates:
        p = history.save_scan(by_date[d], d, "backfill", run_stamp="000000")
        history.save_scan(mom_by_date[d], d, "backfill", run_stamp="000000", prefix="mom")
        m = mom_by_date[d]
        print(f"  {d}: {len(by_date[d])} CIP, {sum(r['strategy'] == 'GFS' for r in m)} GFS, "
              f"{sum(r['strategy'] == 'AGFS' for r in m)} AGFS -> {os.path.basename(p)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
