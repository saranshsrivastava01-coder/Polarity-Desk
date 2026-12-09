"""
backtest_simple.py
------------------------------------------------------------------
Shared no-hindsight backtest driver for the simpler, single-condition-set
screeners: POS-HM, POS-HM Daily and Weekly RSI-SMA. Unlike CIP's walk-forward
geometry (backtest.py) or GFS/AGFS's own dedicated script (backtest_momentum.py),
all three share one shape: an indicators() + flags() pair, one boolean condition
set, no multi-strategy split. One driver here runs all three; see run() calls in
main() below.

An "event" is the first bar a stock meets the strategy's conditions (it
didn't meet them the previous bar), so a stock that stays qualified for a
long stretch isn't counted repeatedly. Entry at that bar's close; return is
measured over each of `H` bars forward (trading days for a daily screener,
weekly bars for a weekly one -- POS-HM and Weekly RSI-SMA use weekly bars
throughout, same convention backtest.py already uses for CIP's own weekly
back-test, since translating a weekly signal's holding period into trading
days would need a second daily/weekly bridge for no real benefit here).
The baseline is the average forward return of every bar with a fully-formed
indicator reading, in that same universe -- what you'd get with no signal
at all.

Outputs, per name: outputs/backtest_<name>_events.csv (columns: symbol,
date, <band metric>, r<H0>, r<H1>, r<H2>), outputs/backtest_<name>_base.json
({"<H>": [mean, hit_rate], ...}), outputs/backtest_<name>.md (human-readable).

Usage:  python backtest_simple.py              (all strategies)
        python backtest_simple.py poshmdaily   (just the named ones)
------------------------------------------------------------------
"""

import os
import json
import numpy as np
import pandas as pd
from multiprocessing import Pool

import sys
import poshm
import poshmdaily
import weeklyrsisma
from run_screener import OUTPUT_DIR

CACHE = os.path.join(OUTPUT_DIR, "cache")
DAILY_H = [5, 10, 20]     # trading days -- same convention as GFS/AGFS
WEEKLY_H = [4, 8, 13]     # weeks -- same convention as CIP's own weekly back-test


def _events_for(ind, fl, band_col, symbol, H):
    """Shared event/baseline extraction once indicators+flags are computed for one symbol."""
    valid = ind[band_col].notna() & fl.notna()
    close = ind.close
    fwd = {h: close.shift(-h) / close - 1 for h in H}
    base = {h: fwd[h][valid].dropna().values for h in H}
    events = []
    first = fl & ~fl.shift(1, fill_value=False)
    for i in np.flatnonzero(first.values):   # by position, not label -- a few cached daily series carry
        day = ind.index[i]                     # duplicate dates, where .loc[day] would return a Series
        row = [symbol, day.date().isoformat(), round(float(ind[band_col].iat[i]), 4)]
        row += [None if pd.isna(fwd[h].iat[i]) else round(float(fwd[h].iat[i]), 4) for h in H]
        events.append(row)
    return events, base, int(fl.sum())


def _one_poshm(symbol):
    df = pd.read_pickle(os.path.join(CACHE, f"{symbol}.pkl"))
    ind = poshm.indicators(df)
    return _events_for(ind, poshm.flags(ind), "rsi_w", symbol, WEEKLY_H)


def _one_poshmdaily(symbol):
    df = pd.read_pickle(os.path.join(CACHE, f"{symbol}.pkl"))
    ind = poshmdaily.indicators(df)
    return _events_for(ind, poshmdaily.flags(ind), "rsi_d", symbol, DAILY_H)


def _one_weeklyrsisma(symbol):
    df = pd.read_pickle(os.path.join(CACHE, f"{symbol}.pkl"))
    ind = weeklyrsisma.indicators(df)
    return _events_for(ind, weeklyrsisma.flags(ind), "rsi_w", symbol, WEEKLY_H)


def run(name, one_fn, tasks, n_symbols, H, description):
    print(f"\n=== {name} ===")
    ev, base_arrs, total = [], {h: [] for h in H}, 0
    with Pool() as pool:
        for i, (e, b, n) in enumerate(pool.imap_unordered(one_fn, tasks, chunksize=4)):
            ev += e
            for h in H:
                if len(b[h]):
                    base_arrs[h].append(b[h])
            total += n
            if i % 100 == 0:
                print(f"  {i + 1}/{n_symbols}", flush=True)
    cols = ["symbol", "date", "band"] + [f"r{h}" for h in H]
    df = pd.DataFrame(ev, columns=cols)
    df.to_csv(os.path.join(OUTPUT_DIR, f"backtest_{name}_events.csv"), index=False)

    base = {}
    for h in H:
        if base_arrs[h]:
            b = np.concatenate(base_arrs[h])
            base[h] = [float(b.mean()), float((b > 0).mean())]
        else:
            base[h] = [0.0, 0.5]
    json.dump(base, open(os.path.join(OUTPUT_DIR, f"backtest_{name}_base.json"), "w"))

    lines = [f"# {name} back-test — {n_symbols} symbols", "", description, "",
             f"Qualifying stock-bars: {total:,}", "",
             f"| Hold | Events | Mean ret | Hit rate | Baseline mean | Baseline hit |", "|---|---|---|---|---|---|"]
    for h in H:
        x = df[f"r{h}"].dropna()
        unit = "weeks" if H is WEEKLY_H else "days"
        if len(x):
            lines.append(f"| {h} {unit} | {len(x):,} | {x.mean():.2%} | {(x > 0).mean():.1%} | {base[h][0]:.2%} | {base[h][1]:.1%} |")
        else:
            lines.append(f"| {h} {unit} | 0 | - | - | {base[h][0]:.2%} | {base[h][1]:.1%} |")
    md = "\n".join(lines)
    open(os.path.join(OUTPUT_DIR, f"backtest_{name}.md"), "w").write(md)
    print(md)


def main():
    symbols = sorted(f[:-4] for f in os.listdir(CACHE) if f.endswith(".pkl"))
    n = len(symbols)
    only = set(sys.argv[1:])
    jobs = [
        ("poshm", _one_poshm, WEEKLY_H, "Weekly RSI(14)>70, Williams %R(14)>-20, CCI(20)>100. "
         "Event = first week all three hold. Baseline = any stock, any week."),
        ("poshmdaily", _one_poshmdaily, DAILY_H, "Daily RSI(14)>65, Williams %R(140)>-20, CCI(200)>100. "
         "Event = first day all three hold. Baseline = any stock, any day."),
        ("weeklyrsisma", _one_weeklyrsisma, WEEKLY_H, "Weekly RSI(14)>60 and close above the 10-week SMA. "
         "Event = first week both hold. Baseline = any stock, any week."),
    ]
    for name, fn, H, desc in jobs:
        if not only or name in only:
            run(name, fn, symbols, n, H, desc)

if __name__ == "__main__":
    main()
