"""
backtest.py
------------------------------------------------------------------
Walk-forward test of the S/R flip signal. At each step t the detector
sees ONLY bars up to t (no look-ahead). A signal "fires" when a flip's
retest bar == t. Trade: long after resistance->support, short after
support->resistance, entered at close[t], measured over N bars.

Compared against a baseline: the same-direction forward return taken
at every bar (what you'd get with no signal at all).

Usage:  python backtest.py [n_symbols] [timeframe]   (daily|weekly)
Uses the price cache in outputs/cache/ (built by build_portal.py) and all CPU cores.
------------------------------------------------------------------
"""

import os
import sys
import pickle
import numpy as np
import pandas as pd

from sr_flip import atr, find_swing_points, cluster_zones, detect_flips, score_flip
from dhan_helper import (get_access_token, get_nifty500_symbols,
                         build_security_id_map, fetch_history, resample, throttle)
from run_screener import OUTPUT_DIR, TIMEFRAME_WEIGHTS

CACHE = os.path.join(OUTPUT_DIR, "cache")
HORIZON = {"daily": [5, 10, 20], "weekly": [4, 8, 13]}
STEP = {"daily": 3, "weekly": 1}
WARMUP = {"daily": 250, "weekly": 80}


def load(symbol, token, sec):
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, f"{symbol}.pkl")
    if os.path.exists(p):
        return pickle.load(open(p, "rb"))
    df = fetch_history(token, sec[symbol], days_back=2500)
    pickle.dump(df, open(p, "wb"))
    return df


def signals_for(df, tf):
    """All walk-forward signals for one symbol/timeframe -> list of dicts."""
    out, n = [], len(df)
    seen = set()
    for t in range(WARMUP[tf], n - 1, STEP[tf]):
        sub = df.iloc[: t + 1]
        a = atr(sub)
        hi, lo = find_swing_points(sub)   # left/right come from config.py's defaults on sr_flip.find_swing_points
        for f in detect_flips(sub, cluster_zones(sub, hi, lo, a), a):
            # fires now = retest within the bars since the previous step
            if t - STEP[tf] < f["retest_idx"] <= t:
                key = (round(f["zone_level"], 1), f["breakout_idx"])
                if key in seen:
                    continue
                seen.add(key)
                f["t"] = f["retest_idx"]
                f["age"] = f["level_age_bars"] / (t + 1)
                f["score"] = score_flip(f, t + 1, TIMEFRAME_WEIGHTS[tf])
                out.append(f)
    return out


def work(args):
    """One symbol -> (signal rows, baseline return arrays). Cache-only, no API calls."""
    s, tf = args
    p = os.path.join(CACHE, f"{s}.pkl")
    if not os.path.exists(p):
        return s, [], {}
    d = pickle.load(open(p, "rb"))
    df = d if tf == "daily" else resample(d, "W")
    if len(df) < WARMUP[tf] + 30:
        return s, [], {}
    close = df["close"].values
    base = {h: pd.Series(close).pct_change(h).shift(-h).dropna().values[WARMUP[tf]:] for h in HORIZON[tf]}
    rows = []
    for f in signals_for(df, tf):
        sign = 1 if f["new_role"] == "support" else -1
        row = {"symbol": s, "dir": sign, "score": f["score"], "vol": f["breakout_vol_confirmed"],
               "touches": f["touch_count"], "age": round(f["age"], 4)}
        t = f["t"]
        for h in HORIZON[tf]:
            row[f"r{h}"] = sign * (close[t + h] / close[t] - 1) if t + h < len(close) else np.nan
        rows.append(row)
    return s, rows, base


def main(n_symbols=30, tf="daily"):
    from multiprocessing import Pool
    syms = sorted(f[:-4] for f in os.listdir(CACHE) if f.endswith(".pkl"))
    syms = syms[:: max(1, len(syms) // n_symbols)][:n_symbols]
    rows, base = [], {h: [] for h in HORIZON[tf]}
    with Pool() as pool:
        for i, (s, r, b) in enumerate(pool.imap_unordered(work, [(s, tf) for s in syms], chunksize=1)):
            rows += r
            for h, arr in b.items():
                base[h].append(arr)
            if i % 25 == 0:
                print(f"  {i + 1}/{len(syms)} symbols, {len(rows)} signals", flush=True)
    symbols = syms
    _report(rows, base, symbols, tf)


def _report(rows, base, symbols, tf):
    r = pd.DataFrame(rows)
    if r.empty:
        print("No signals.")
        return
    lines = [f"# Back-test — {tf}, {len(symbols)} symbols, {len(r)} signals", ""]
    lines += ["Returns are direction-adjusted (short = inverse). Baseline = same direction, every bar.", "",
              "| Horizon | n | Mean ret | Hit rate | Baseline mean (long) | Baseline hit (long) |", "|---|---|---|---|---|---|"]
    for h in HORIZON[tf]:
        x = r[f"r{h}"].dropna()
        b = np.concatenate(base[h])
        lines.append(f"| {h} bars | {len(x)} | {x.mean():.2%} | {(x > 0).mean():.1%} | {b.mean():.2%} | {(b > 0).mean():.1%} |")
    h = HORIZON[tf][1]
    lines += ["", f"### Splits at {h} bars", "", "| Bucket | n | Mean ret | Hit rate |", "|---|---|---|---|"]
    r["bucket"] = pd.qcut(r["score"], 3, labels=["low score", "mid score", "high score"], duplicates="drop")
    groups = [("all longs (res->sup)", r[r.dir == 1]), ("all shorts (sup->res)", r[r.dir == -1]),
              ("vol confirmed", r[r.vol]), ("not vol confirmed", r[~r.vol])]
    groups += [(str(k), g) for k, g in r.groupby("bucket", observed=True)]
    for name, g in groups:
        x = g[f"r{h}"].dropna()
        if len(x):
            lines.append(f"| {name} | {len(x)} | {x.mean():.2%} | {(x > 0).mean():.1%} |")
    path = os.path.join(OUTPUT_DIR, f"backtest_{tf}.md")
    open(path, "w").write("\n".join(lines))
    r.to_csv(os.path.join(OUTPUT_DIR, f"backtest_{tf}_signals.csv"), index=False)
    print("\n".join(lines), f"\n\nSaved {path}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 30, sys.argv[2] if len(sys.argv) > 2 else "daily")
