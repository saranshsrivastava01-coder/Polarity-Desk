"""
report.py
------------------------------------------------------------------
Builds a review pack from the latest outputs/sr_flips_*.csv:
  outputs/report_<stamp>/summary.md   -- top-N table per timeframe
  outputs/report_<stamp>/<SYMBOL>_<timeframe>.png -- chart per signal

Chart: price (high/low band + close), the flip level, breakout and
retest bars marked. Run automatically after run_screener.py (see
run_screener.main) or by hand:  python report.py [top_n]
------------------------------------------------------------------
"""

import os
import sys
import glob
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import time
import pandas as pd

from sr_flip import atr, find_swing_points, cluster_zones, detect_flips
from dhan_helper import get_access_token, build_security_id_map, fetch_history, resample
from run_screener import OUTPUT_DIR, RECENT_FLIP_WINDOW

BARS_SHOWN = {"daily": 160, "weekly": 130, "monthly": 60}


def latest_csv() -> str:
    files = sorted(glob.glob(os.path.join(OUTPUT_DIR, "sr_flips_*.csv")))
    if not files:
        raise SystemExit("No sr_flips_*.csv in outputs/ -- run run_screener.py first.")
    return files[-1]


def timeframe_df(daily_df: pd.DataFrame, tf: str) -> pd.DataFrame:
    return {"daily": daily_df,
            "weekly": resample(daily_df, "W"),
            "monthly": resample(daily_df, "ME")}[tf]


def draw(symbol, tf, level, df, path):
    atr_s = atr(df)
    hi, lo = find_swing_points(df)   # left/right come from config.py's defaults on sr_flip.find_swing_points
    flips = detect_flips(df, cluster_zones(df, hi, lo, atr_s), atr_s)
    n = len(df)
    # the flip this row refers to: same level, most recent retest
    match = [f for f in flips if abs(f["zone_level"] - level) < 0.01 and
             (n - 1 - f["retest_idx"]) <= RECENT_FLIP_WINDOW]
    show = df.iloc[-BARS_SHOWN[tf]:]
    off = n - len(show)

    fig, ax = plt.subplots(figsize=(9, 4.5))
    x = range(len(show))
    ax.fill_between(x, show["low"], show["high"], color="#c9d6e8", alpha=0.6, lw=0)
    ax.plot(x, show["close"], color="#1f3b63", lw=1.2)
    ax.axhline(level, color="#c0392b", ls="--", lw=1.2, label=f"level {level}")
    title_flip = "flip"
    for f in match[-1:]:
        for key, mark, col in (("breakout_idx", "^", "#2e7d32"), ("retest_idx", "o", "#e67e22")):
            k = f[key] - off
            if 0 <= k < len(show):
                ax.plot(k, show["close"].iat[k], mark, color=col, ms=9, label=key.split("_")[0])
        title_flip = f"{f['original_role']} -> {f['new_role']}"
    ax.set_title(f"{symbol} · {tf} · {title_flip}", fontsize=11)
    ax.set_xticks([0, len(show) - 1])
    ax.set_xticklabels([show.index[0].date(), show.index[-1].date()])
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main(top_n: int = 10):
    csv_path = latest_csv()
    stamp = os.path.basename(csv_path)[len("sr_flips_"):-4]
    out = os.path.join(OUTPUT_DIR, f"report_{stamp}")
    os.makedirs(out, exist_ok=True)

    df = pd.read_csv(csv_path)
    df = df.drop_duplicates(["symbol", "timeframe", "level", "flip"])
    token, sec = get_access_token(), build_security_id_map()

    lines = [f"# S/R flip report — {stamp}", "",
             f"Source: `{os.path.basename(csv_path)}` · {len(df)} signals · "
             f"{df.symbol.nunique()} symbols", ""]
    cache = {}
    for tf in ["monthly", "weekly", "daily"]:
        top = df[df.timeframe == tf].sort_values("score", ascending=False).head(top_n)
        lines += [f"## {tf.capitalize()} — top {len(top)} of {(df.timeframe == tf).sum()}", "",
                  "| # | Symbol | Flip | Level | Score | Touches | Vol |", "|---|---|---|---|---|---|---|"]
        for rank, r in enumerate(top.itertuples(), 1):
            lines.append(f"| {rank} | {r.symbol} | {r.flip} | {r.level} | {r.score} | {r.touches} | "
                         f"{'yes' if r.vol_confirmed else 'no'} |")
            try:
                if r.symbol not in cache:
                    cache[r.symbol] = fetch_history(token, sec[r.symbol], days_back=2500)
                    time.sleep(1.2)  # stay under Dhan's data-API rate limit
                draw(r.symbol, tf, r.level, timeframe_df(cache[r.symbol], tf),
                     os.path.join(out, f"{r.symbol}_{tf}.png"))
            except Exception as e:
                print(f"  ! chart {r.symbol} {tf}: {e}")
        lines.append("")
    with open(os.path.join(out, "summary.md"), "w") as f:
        f.write("\n".join(lines))
    print(f"Report written to {out}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 10)
