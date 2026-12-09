"""
poshmdaily.py
------------------------------------------------------------------
POS-HM Daily -- a daily-basis sibling of POS-HM (poshm.py): the same
three-indicator shape, but evaluated on DAILY bars instead of weekly-
resampled ones, with a looser RSI threshold. Kept as its own file rather
than folded into poshm.py, since it's a genuinely different signal (can
flip on any trading day, not just when a new weekly candle closes) --
same reasoning as every other sibling screener in this project.

All three must hold on the SAME daily bar:
  * Daily RSI(14)          > 65
  * Daily Williams %R(140) > -20
  * Daily CCI(200)         > 100

Folded into the daily run (run_screener.py), straight off cached daily
OHLC -- no resampling step needed, unlike poshm.py's weekly version.
Being daily-basis makes it meaningfully change every scan, which is what
makes its "weekly list" / "monthly list" consistency rollups (see
build_portal.py's poshmdaily_weekly_rows/poshmdaily_monthly_rows)
worthwhile: for POS-HM's own weekly-basis rule, "held every day of the
week" would already be close to guaranteed for most of the week and
wouldn't say much.

Stocks are also classified small/mid/large cap by actual market cap in Rs
crore (see dhan_helper.get_market_caps/classify_cap).
------------------------------------------------------------------
"""

import pandas as pd

from indicators import rsi, williams_r, cci
from config import POSHM_DAILY

RSI_N, WR_N, CCI_N = POSHM_DAILY["rsi_n"], POSHM_DAILY["wr_n"], POSHM_DAILY["cci_n"]
RSI_MIN, WR_MIN, CCI_MIN = POSHM_DAILY["rsi_min"], POSHM_DAILY["wr_min"], POSHM_DAILY["cci_min"]


def indicators(daily_df: pd.DataFrame) -> pd.DataFrame:
    """One row per daily bar: close, rsi_d, wr_d, cci_d."""
    return pd.DataFrame({
        "close": daily_df["close"],
        "rsi_d": rsi(daily_df["close"], RSI_N),
        "wr_d": williams_r(daily_df["high"], daily_df["low"], daily_df["close"], WR_N),
        "cci_d": cci(daily_df["high"], daily_df["low"], daily_df["close"], CCI_N),
    }, index=daily_df.index)


def flags(ind: pd.DataFrame) -> pd.Series:
    """True on days where all three POS-HM Daily conditions hold."""
    return (ind.rsi_d > RSI_MIN) & (ind.wr_d > WR_MIN) & (ind.cci_d > CCI_MIN)


def scan_row(symbol: str, daily_df: pd.DataFrame, cap: str = None) -> dict:
    """Live scan: match as of the latest daily bar, or {} if none."""
    ind = indicators(daily_df)
    if ind.empty or ind.iloc[-1].isna().any() or not bool(flags(ind).iloc[-1]):
        return {}
    r = ind.iloc[-1]
    return {
        "symbol": symbol, "cap": cap or "unclassified",
        "rsi_d": round(float(r.rsi_d), 1), "wr_d": round(float(r.wr_d), 1),
        "cci_d": round(float(r.cci_d), 1), "close": round(float(r.close), 2),
    }
