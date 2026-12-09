"""
momentum.py
------------------------------------------------------------------
GFS and AGFS stock selection, evaluated on the Nifty 500 daily data.

GFS:
  * Monthly RSI(14) > 60
  * Weekly  RSI(14) > 60
  * Daily   RSI(14) between 38 and 43 (inclusive)

AGFS:
  * Monthly RSI(14) > 60
  * Weekly  RSI(14) > 60
  * Weekly close > previous week's close
  * CMP (latest close) > daily EMA(20)
  * Daily RSI(14) > 60

RSI is Wilder's (as on TradingView: RMA seeded with a 14-bar SMA). Weekly
and monthly RSI include the still-forming bar, exactly as a chart shows it
mid-week / mid-month. Every indicator is computed causally (uses only data
up to that day), so the same code drives the live scan, backfilled history
and the back-test with no hindsight.
------------------------------------------------------------------
"""

import numpy as np
import pandas as pd

from config import GFS_AGFS

N = GFS_AGFS["rsi_n"]
STRATEGIES = ("GFS", "AGFS")
# Which EMA(20) each strategy's output row reports as "ema20" (informational only for GFS since
# its 2026-09 rule change dropped the "CMP > EMA 20" condition from the actual GFS filter below;
# still a live pass/fail gate for AGFS, via daily EMA 20). GFS keeps reporting the weekly one --
# with a daily RSI of 38-43, price is almost never above its DAILY 20 EMA (1 stock-day in
# 582,000), so a daily reading would show close to nothing meaningful here either way.
EMA_USED = {"GFS": "ema20_w", "AGFS": "ema20"}


def _rma(x: np.ndarray, n: int = N) -> np.ndarray:
    """Wilder smoothing. x[0] is NaN (no change on the first bar); seed = mean of x[1..n]."""
    out = np.full(len(x), np.nan)
    if len(x) <= n:
        return out
    out[n] = np.mean(x[1:n + 1])
    for i in range(n + 1, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def _rsi(au, ad):
    with np.errstate(divide="ignore", invalid="ignore"):
        rsi = 100 - 100 / (1 + au / ad)
    return np.where((ad == 0) & (au > 0), 100.0, rsi)


def _split(close: np.ndarray):
    d = np.diff(close, prepend=np.nan)
    return np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)


def _asof_rsi(close: pd.Series, rule: str):
    """
    RSI of the weekly ('W') or monthly ('ME') series as it stands at each daily bar: completed
    periods plus the partial current one. Also returns the previous completed period's close.
    """
    per = close.resample(rule).last().dropna()
    pc = per.values
    up, dn = _split(pc)
    au, ad = _rma(up), _rma(dn)
    freq = "W-SUN" if rule == "W" else "M"
    label = close.index.to_period(freq).end_time.normalize()
    pos = per.index.get_indexer(label)
    prev = pos - 1
    ok = prev >= 0
    pv = np.where(ok, pc[np.clip(prev, 0, None)], np.nan)
    chg = close.values - pv
    au_t = (np.where(ok, au[np.clip(prev, 0, None)], np.nan) * (N - 1) + np.maximum(chg, 0)) / N
    ad_t = (np.where(ok, ad[np.clip(prev, 0, None)], np.nan) * (N - 1) + np.maximum(-chg, 0)) / N
    return _rsi(au_t, ad_t), pv


def _asof_ema(close: pd.Series, rule: str, span: int = 20) -> np.ndarray:
    """EMA(span) of the weekly/monthly closes as it stands at each daily bar (partial bar included)."""
    per = close.resample(rule).last().dropna()
    e = per.ewm(span=span, adjust=False).mean().values
    label = close.index.to_period("W-SUN" if rule == "W" else "M").end_time.normalize()
    prev = per.index.get_indexer(label) - 1
    a = 2 / (span + 1)
    pe = np.where(prev >= 0, e[np.clip(prev, 0, None)], np.nan)
    return a * close.values + (1 - a) * pe


def indicators(daily_df: pd.DataFrame) -> pd.DataFrame:
    """One row per trading day: close, ema20, rsi_d, rsi_w, rsi_m, wk_chg (vs previous week's close)."""
    daily_df = daily_df[~daily_df.index.duplicated(keep="last")]      # a few symbols have a repeated date
    close = daily_df["close"].astype(float)
    up, dn = _split(close.values)
    rsi_d = _rsi(_rma(up), _rma(dn))
    rsi_w, prev_wk = _asof_rsi(close, "W")
    rsi_m, _ = _asof_rsi(close, "ME")
    return pd.DataFrame({
        "close": close.values,
        "ema20": close.ewm(span=GFS_AGFS["agfs_ema_n"], adjust=False).mean().values,
        "ema20_w": _asof_ema(close, "W"),
        "rsi_d": rsi_d, "rsi_w": rsi_w, "rsi_m": rsi_m,
        "wk_chg": close.values / prev_wk - 1,
    }, index=daily_df.index)


def flags(ind: pd.DataFrame) -> pd.DataFrame:
    """Boolean GFS / AGFS columns per day."""
    rmin = GFS_AGFS["rsi_momentum_min"]
    momentum_ok = (ind.rsi_m > rmin) & (ind.rsi_w > rmin)   # shared by both: monthly and weekly RSI > rmin
    return pd.DataFrame({
        "GFS": momentum_ok & (ind.rsi_d >= GFS_AGFS["gfs_daily_rsi_lo"]) & (ind.rsi_d <= GFS_AGFS["gfs_daily_rsi_hi"]),
        "AGFS": momentum_ok & (ind.wk_chg > 0) & (ind.close > ind.ema20) & (ind.rsi_d > GFS_AGFS["agfs_daily_rsi_min"]),
    })


def rows_at(symbol: str, ind: pd.DataFrame, fl: pd.DataFrame, day) -> list:
    """Scan rows for one symbol as of a trading day (empty when it matches nothing / isn't trading)."""
    day = pd.Timestamp(day)
    if day not in ind.index:
        return []
    r, f = ind.loc[day], fl.loc[day]
    return [{
        "symbol": symbol, "strategy": s,
        "rsi_d": round(float(r.rsi_d), 1), "rsi_w": round(float(r.rsi_w), 1), "rsi_m": round(float(r.rsi_m), 1),
        "close": round(float(r.close), 2), "ema20": round(float(r[EMA_USED[s]]), 2),
        "wk_chg": round(float(r.wk_chg), 4),
    } for s in STRATEGIES if bool(f[s])]


def scan_rows(symbol: str, daily_df: pd.DataFrame) -> list:
    """Live scan: matches as of the latest bar."""
    ind = indicators(daily_df)
    return rows_at(symbol, ind, flags(ind), ind.index[-1])
