"""
indicators.py
------------------------------------------------------------------
Shared causal technical-indicator helpers, computed on whatever OHLC
bars they're given (daily, weekly, ...) -- used by poshm.py. Each
value only depends on bars up to and including its own row, so the
same code drives the live scan and any future backfill/back-test with
no hindsight.

RSI uses Wilder's smoothing (RMA seeded with an n-bar SMA), the same
convention TradingView uses and that momentum.py's daily RSI already
follows -- duplicated here in a plain (non cross-timeframe) form rather
than imported, since momentum.py's version is specialised for blending
daily/weekly/monthly causally within one daily row.
------------------------------------------------------------------
"""

import numpy as np
import pandas as pd


def _rma(x: np.ndarray, n: int) -> np.ndarray:
    """Wilder smoothing. out[0..n-1] is NaN; seed = mean of x[1..n]."""
    out = np.full(len(x), np.nan)
    if len(x) <= n:
        return out
    out[n] = np.mean(x[1:n + 1])
    for i in range(n + 1, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI(n)."""
    c = close.astype(float).values
    d = np.diff(c, prepend=np.nan)
    up, dn = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    au, ad = _rma(up, n), _rma(dn, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = 100 - 100 / (1 + au / ad)
    r = np.where((ad == 0) & (au > 0), 100.0, r)
    return pd.Series(r, index=close.index)


def williams_r(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    """Williams %R(n): 0 (strongest) to -100 (weakest), relative to the n-bar high/low range."""
    hh = high.rolling(n).max()
    ll = low.rolling(n).min()
    rng = (hh - ll).replace(0, np.nan)
    return (hh - close) / rng * -100


def cci(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 20) -> pd.Series:
    """Commodity Channel Index(n): typical price vs its n-bar SMA, scaled by mean absolute deviation."""
    tp = (high + low + close) / 3
    sma_tp = tp.rolling(n).mean()
    mad = tp.rolling(n).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True).replace(0, np.nan)
    return (tp - sma_tp) / (0.015 * mad)


def sma(close: pd.Series, n: int) -> pd.Series:
    """Simple moving average(n)."""
    return close.rolling(n).mean()


def ema(close: pd.Series, n: int) -> pd.Series:
    """Exponential moving average(n)."""
    return close.ewm(span=n, adjust=False).mean()


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    """On-Balance Volume: running total of volume, added on an up close, subtracted on a down
    close, unchanged on a flat one. First bar contributes 0 (no prior close to compare against);
    that's a fixed convention choice (some charting tools instead seed it with the first day's own
    volume), but it only ever shifts the whole series by a constant, which never affects an
    "OBV > its own EMA" comparison -- an EMA is linear, so the same constant shifts both sides."""
    direction = np.sign(close.diff().fillna(0))
    return (direction * volume).cumsum()


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    """Standard EMA-based MACD. Returns (macd_line, signal_line), both pd.Series."""
    macd_line = close.ewm(span=fast, adjust=False).mean() - close.ewm(span=slow, adjust=False).mean()
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    return macd_line, signal_line


def rolling_beta(returns: pd.Series, bench_returns: pd.Series, n: int = 252) -> pd.Series:
    """n-bar rolling beta of `returns` against `bench_returns` (aligned by index): cov / var."""
    return returns.rolling(n).cov(bench_returns) / bench_returns.rolling(n).var()
