"""
backtest_momentum.py
------------------------------------------------------------------
No-hindsight test of GFS and AGFS over all cached Nifty 500 history.

An "event" is the first day a stock meets the strategy's conditions (it
did not meet them the day before), so a stock that stays qualified for
weeks isn't counted repeatedly. Entry at that day's close; return is
measured over the next 5 / 10 / 20 trading days. The baseline is the
average return of buying any stock on any day over the same period.

Outputs: outputs/backtest_mom_events.csv, outputs/backtest_mom.md,
         outputs/backtest_mom_base.json
Usage:   python backtest_momentum.py
------------------------------------------------------------------
"""

import os
import json
import numpy as np
import pandas as pd
from multiprocessing import Pool

import momentum
from run_screener import OUTPUT_DIR

CACHE = os.path.join(OUTPUT_DIR, "cache")
H = [5, 10, 20]


def one(symbol):
    df = pd.read_pickle(os.path.join(CACHE, f"{symbol}.pkl"))
    ind = momentum.indicators(df)
    fl = momentum.flags(ind)
    valid = ind.rsi_m.notna()
    close = ind.close
    fwd = {h: close.shift(-h) / close - 1 for h in H}
    base = {h: fwd[h][valid].dropna().values for h in H}
    events = []
    for s in momentum.STRATEGIES:
        first = fl[s] & ~fl[s].shift(1, fill_value=False)
        for day in ind.index[first.values]:
            r = ind.loc[day]
            events.append([s, symbol, day.date().isoformat(), r.rsi_d, r.rsi_w, r.rsi_m,
                           r.close / r.ema20 - 1, r.wk_chg] + [fwd[h].loc[day] for h in H])
    return events, base, int(fl.GFS.sum()), int(fl.AGFS.sum())


def main():
    syms = sorted(f[:-4] for f in os.listdir(CACHE) if f.endswith(".pkl"))
    ev, base, days = [], {h: [] for h in H}, {"GFS": 0, "AGFS": 0}
    with Pool() as pool:
        for e, b, g, a in pool.imap_unordered(one, syms, chunksize=4):
            ev += e
            for h in H:
                base[h].append(b[h])
            days["GFS"] += g
            days["AGFS"] += a
    cols = ["strategy", "symbol", "date", "rsi_d", "rsi_w", "rsi_m", "ema_dist", "wk_chg"] + [f"r{h}" for h in H] 
    df = pd.DataFrame(ev, columns=cols)
    df.to_csv(os.path.join(OUTPUT_DIR, "backtest_mom_events.csv"), index=False)

    bl = {}
    for h in H:
        b = np.concatenate(base[h])
        bl[h] = [float(b.mean()), float((b > 0).mean())]
    json.dump(bl, open(os.path.join(OUTPUT_DIR, "backtest_mom_base.json"), "w"))

    lines = [f"# GFS / AGFS back-test - {len(syms)} symbols", "",
             "Event = first day the conditions are met. Baseline = any stock, any day.", "",
             f"Qualifying stock-days: GFS {days['GFS']:,}, AGFS {days['AGFS']:,}", "",
             "| Strategy | Hold | Events | Mean ret | Hit rate | Baseline mean | Baseline hit |", "|---|---|---|---|---|---|---|"]
    for s in momentum.STRATEGIES:
        d = df[df.strategy == s]
        for h in H:
            x = d[f"r{h}"].dropna()
            if len(x):
                lines.append(f"| {s} | {h} days | {len(x):,} | {x.mean():.2%} | {(x > 0).mean():.1%} | {bl[h][0]:.2%} | {bl[h][1]:.1%} |")
            else:
                lines.append(f"| {s} | {h} days | 0 | - | - | {bl[h][0]:.2%} | {bl[h][1]:.1%} |")
    open(os.path.join(OUTPUT_DIR, "backtest_mom.md"), "w").write("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
