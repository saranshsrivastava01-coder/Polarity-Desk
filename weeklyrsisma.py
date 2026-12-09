"""
weeklyrsisma.py
------------------------------------------------------------------
"Weekly RSI-SMA" -- a weekly-timeframe screener, evaluated daily on the Nifty
500 universe. Both must hold on the weekly candle (every completed week, plus
the still-forming current week, exactly as a weekly chart shows it mid-week --
the same "as-of" convention POS-HM already uses):
  * Weekly RSI(14)   > 60
  * Close            > weekly SMA(10)

Folded into the daily run (run_screener.py), on weekly-resampled bars, same as
POS-HM -- so a given week's numbers only really move as new daily bars land in
that week's still-forming candle, not on some separate schedule.

On top of that daily scan, a separate weekly rollup (build_portal.py's
weekly_consistency_rows()) tracks, for each ISO week, which stocks matched on
EVERY trading day scanned so far that week -- the "final weekly list" this
screener exists for. A week is complete once it has 5 scanned days or a newer
week has started; until then its row shows how many of the days-so-far it's
held up, live.

Stocks are classified small/mid/large cap the same way as POS-HM/Super
Momentum (actual market cap in Rs crore, see dhan_helper.get_market_caps).
------------------------------------------------------------------
"""

import pandas as pd

from dhan_helper import resample
from indicators import rsi, sma
from config import WEEKLY_RSI_SMA

RSI_N, SMA_N = WEEKLY_RSI_SMA["rsi_n"], WEEKLY_RSI_SMA["sma_n"]
RSI_MIN = WEEKLY_RSI_SMA["rsi_min"]


def indicators(daily_df: pd.DataFrame) -> pd.DataFrame:
    """One row per weekly bar: close, rsi_w, sma_w."""
    wk = resample(daily_df, "W")
    return pd.DataFrame({
        "close": wk["close"],
        "rsi_w": rsi(wk["close"], RSI_N),
        "sma_w": sma(wk["close"], SMA_N),
    }, index=wk.index)


def flags(ind: pd.DataFrame) -> pd.Series:
    """True on weeks where both Weekly RSI-SMA conditions hold."""
    return (ind.rsi_w > RSI_MIN) & (ind.close > ind.sma_w)


def scan_row(symbol: str, daily_df: pd.DataFrame, cap: str = None) -> dict:
    """Live scan: match as of the latest (possibly still-forming) week, or {} if none."""
    ind = indicators(daily_df)
    if ind.empty or ind.iloc[-1].isna().any() or not bool(flags(ind).iloc[-1]):
        return {}
    r = ind.iloc[-1]
    dist = float(r.close) - float(r.sma_w)
    return {
        "symbol": symbol, "cap": cap or "unclassified",
        "rsi_w": round(float(r.rsi_w), 1), "close": round(float(r.close), 2),
        "sma_w": round(float(r.sma_w), 2),
        "dist_abs": round(dist, 2), "dist_pct": round(dist / float(r.sma_w), 4),
    }
