"""
poshm.py
------------------------------------------------------------------
POS-HM -- positional trading screener, evaluated on weekly bars.

All three must hold on the weekly candle (every completed week, plus the
still-forming current week exactly as a chart shows it mid-week):
  * Weekly RSI(14)         > 70
  * Weekly Williams %R(14) > -20
  * Weekly CCI(20)         > 100

Folded into the daily run (run_screener.py), on weekly-resampled bars --
the same pattern the CIP screener already uses for its weekly/monthly
timeframes -- so results only meaningfully change when a new weekly
candle actually closes, with no separate schedule needed.

Stocks are also classified small / mid / large cap by actual market cap in Rs crore
(see dhan_helper.get_market_caps / classify_cap).
------------------------------------------------------------------
"""

import pandas as pd

from dhan_helper import resample
from indicators import rsi, williams_r, cci
from config import POSHM

RSI_N, WR_N, CCI_N = POSHM["rsi_n"], POSHM["wr_n"], POSHM["cci_n"]
RSI_MIN, WR_MIN, CCI_MIN = POSHM["rsi_min"], POSHM["wr_min"], POSHM["cci_min"]


def indicators(daily_df: pd.DataFrame) -> pd.DataFrame:
    """One row per weekly bar: close, rsi_w, wr_w, cci_w."""
    wk = resample(daily_df, "W")
    return pd.DataFrame({
        "close": wk["close"],
        "rsi_w": rsi(wk["close"], RSI_N),
        "wr_w": williams_r(wk["high"], wk["low"], wk["close"], WR_N),
        "cci_w": cci(wk["high"], wk["low"], wk["close"], CCI_N),
    }, index=wk.index)


def flags(ind: pd.DataFrame) -> pd.Series:
    """True on weeks where all three POS-HM conditions hold."""
    return (ind.rsi_w > RSI_MIN) & (ind.wr_w > WR_MIN) & (ind.cci_w > CCI_MIN)


def scan_row(symbol: str, daily_df: pd.DataFrame, cap: str = None) -> dict:
    """Live scan: match as of the latest (possibly still-forming) week, or {} if none."""
    ind = indicators(daily_df)
    if ind.empty or ind.iloc[-1].isna().any() or not bool(flags(ind).iloc[-1]):
        return {}
    r = ind.iloc[-1]
    return {
        "symbol": symbol, "cap": cap or "unclassified",
        "rsi_w": round(float(r.rsi_w), 1), "wr_w": round(float(r.wr_w), 1),
        "cci_w": round(float(r.cci_w), 1), "close": round(float(r.close), 2),
    }
