"""
backtest_weekly_rsi_trade.py
------------------------------------------------------------------
Trade-by-trade back-test of a specific weekly RSI strategy, run on
LARGE-CAP Nifty 500 stocks only, over all cached price history:

  1. Scan (Sunday, i.e. using each COMPLETED week's own close): weekly
     RSI(14) > 60.
  2. Entry: buy at the OPEN of the next trading day after that week ends
     (nominally the following Monday; the next trading day if Monday is
     a holiday).
  3. Exit: sell at the CLOSE of the first day the daily close falls below
     the "governing" 20-week SMA -- a step line that updates once a week:
     each week's governing SMA is fixed to the SMA(20) of the most
     recently COMPLETED week, and every day within the following week is
     checked against that same fixed value, not just re-evaluated once a
     week. (Both the daily-check cadence and the Monday-open entry price
     were explicit choices, not defaults -- see the chat this was built
     from if the rule ever needs revisiting.)

This is a genuinely different exercise from the "Weekly RSI-SMA" screener
elsewhere in this project (weeklyrsisma.py / config.py's WEEKLY_RSI_SMA):
different SMA period (20 weeks here, not 10), a trailing-stop-style exit
instead of a same-day "close > SMA" filter, and variable holding periods
per trade instead of a fixed 5/10/20-day/week horizon. Kept entirely
separate on purpose, so this never touches that screener's file or config
as a side effect (same reasoning as backfill_weeklyrsisma.py being its own
script rather than folded into backfill.py).

No cap restriction lives inside the detector itself; main() below filters
to "large" cap only, using the same classification build_portal.py and
dhan_helper.py already use (outputs/market_caps.csv). Runs on whatever
history is already cached in outputs/cache/ (up to ~2,500 daily bars per
symbol -- the most run_screener.py has ever asked Dhan for); no live API
call is made here.

Usage: python backtest_weekly_rsi_trade.py
Outputs: outputs/backtest_weekly_rsi_trade.csv (one row per trade),
         outputs/backtest_weekly_rsi_trade.md (summary)
------------------------------------------------------------------
"""

import os
import numpy as np
import pandas as pd
from multiprocessing import Pool

from dhan_helper import resample, LARGE_CAP_MIN_CR
from indicators import rsi, sma
from run_screener import OUTPUT_DIR

CACHE = os.path.join(OUTPUT_DIR, "cache")
RSI_N, RSI_MIN, SMA_N = 14, 60, 20
MIN_BARS = 250   # a symbol needs at least this many cached daily bars to bother with


def _trades_for(symbol):
    df = pd.read_pickle(os.path.join(CACHE, f"{symbol}.pkl"))
    df = df[~df.index.duplicated(keep="last")]
    if len(df) < MIN_BARS:
        return []
    wk = resample(df, "W")
    if len(wk) < SMA_N + RSI_N:
        return []
    rsi_w = rsi(wk["close"], RSI_N).values
    sma_w = sma(wk["close"], SMA_N).values
    wk_index = wk.index.values
    n_weeks = len(wk)

    week_pos = np.searchsorted(wk_index, df.index.values, side="left")   # which week bucket each day belongs to
    governing = np.full(len(df), np.nan)          # the fixed weekly-SMA line each day is checked against --
    valid = week_pos >= 1                          # the PRIOR completed week's SMA(20), held for the whole
    governing[valid] = sma_w[np.clip(week_pos[valid] - 1, 0, n_weeks - 1)]   # following week

    closes, opens, dates = df["close"].values, df["open"].values, df.index

    trades = []
    i = 0
    while i < n_weeks - 1:   # the last week can't itself be a signal -- there's no "following day" yet to enter on
        if np.isnan(rsi_w[i]) or rsi_w[i] <= RSI_MIN:
            i += 1
            continue
        entry_pos = df.index.searchsorted(wk_index[i], side="right")
        if entry_pos >= len(df):
            break   # no trading days left at all after this week
        entry_price = opens[entry_pos]
        if np.isnan(entry_price) or entry_price <= 0:
            i += 1
            continue
        exit_pos = None
        for j in range(entry_pos + 1, len(df)):
            g = governing[j]
            if not np.isnan(g) and closes[j] < g:
                exit_pos = j
                break
        if exit_pos is not None:
            exit_price, still_open = closes[exit_pos], False
        else:
            exit_pos, exit_price, still_open = len(df) - 1, closes[-1], True
        entry_date, exit_date = dates[entry_pos], dates[exit_pos]
        ret = exit_price / entry_price - 1
        trades.append([symbol, entry_date.date().isoformat(), round(float(entry_price), 2),
                        exit_date.date().isoformat(), round(float(exit_price), 2),
                        int((exit_date - entry_date).days), round(float(ret), 4), bool(still_open)])
        i = max(i + 1, int(week_pos[exit_pos]) + 1)   # resume scanning only after this trade's exit week closes --
        if still_open:                                 # one trade open per symbol at a time
            break
    return trades


def main():
    cap_cache = os.path.join(OUTPUT_DIR, "market_caps.csv")
    cap_of = dict(zip(*(pd.read_csv(cap_cache)[c] for c in ("symbol", "cap")))) if os.path.exists(cap_cache) else {}
    all_symbols = sorted(f[:-4] for f in os.listdir(CACHE) if f.endswith(".pkl"))
    symbols = [s for s in all_symbols if cap_of.get(s) == "large"]
    print(f"{len(symbols)} of {len(all_symbols)} cached symbols are large-cap (> Rs {LARGE_CAP_MIN_CR:,}cr); "
          f"running the trade back-test on those only.")

    all_trades = []
    with Pool() as pool:
        for i, trades in enumerate(pool.imap_unordered(_trades_for, symbols, chunksize=4)):
            all_trades += trades
            if i % 50 == 0:
                print(f"  {i + 1}/{len(symbols)}", flush=True)

    cols = ["symbol", "entry_date", "entry_price", "exit_date", "exit_price", "holding_days", "return_pct", "still_open"]
    df = pd.DataFrame(all_trades, columns=cols)
    df.to_csv(os.path.join(OUTPUT_DIR, "backtest_weekly_rsi_trade.csv"), index=False)

    n = len(df)
    lines = [f"# Weekly RSI Trade back-test — large-cap only, {len(symbols)} symbols", "",
             "Rule: weekly RSI(14) > 60 on a completed week (checked Sunday) -> buy at the open of the next "
             "trading day (the following Monday). Exit at the close of the first day the daily close falls "
             "below the governing 20-week SMA (a step line updating once a week, from the most recently "
             "completed week, checked every day). No fees or slippage; one trade open per symbol at a time.", ""]
    if n:
        closed = df[~df.still_open]
        lines += [f"Total trades: {n:,} ({len(closed):,} closed, {n - len(closed):,} still open at the end of history)",
                  "", f"Mean return: {df.return_pct.mean():.2%} · Median: {df.return_pct.median():.2%} · "
                      f"Win rate: {(df.return_pct > 0).mean():.1%} · Mean holding: {df.holding_days.mean():.0f} days"]
    else:
        lines.append("No trades triggered.")
    md = "\n".join(lines)
    open(os.path.join(OUTPUT_DIR, "backtest_weekly_rsi_trade.md"), "w").write(md)
    print(md)


if __name__ == "__main__":
    main()
