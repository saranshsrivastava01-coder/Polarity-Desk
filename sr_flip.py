"""
sr_flip.py
------------------------------------------------------------------
Support/Resistance "role reversal" (polarity flip) detection.

Pipeline:
  1. find_swing_points()    -> raw fractal swing highs/lows
  2. cluster_zones()        -> merge nearby swing prices into price ZONES,
                                tag each zone support/resistance by which
                                kind of swing dominates it
  3. detect_flips()         -> walk forward through time: find a confirmed
                                breakout of a zone, then a successful
                                retest -> that's the flip event
  4. score_flip()           -> weight each flip by touch count, breakout
                                volume, level age, timeframe, and
                                (optionally) volume-profile confluence

Works on any OHLCV dataframe with columns: open, high, low, close, volume
and a datetime index. Use the same functions on daily, weekly and
monthly-resampled data to get flips per timeframe.

This is a heuristic pattern-recognition tool, not a guaranteed edge.
Back-test any parameter changes before trusting the scores live.
------------------------------------------------------------------
"""

import numpy as np
import pandas as pd

from config import CIP

# Function default arguments below are sourced from config.py (evaluated once at import time),
# so a value changed there takes effect without touching this file -- see config.py's own
# docstring for how a change gets applied (it isn't automatic; a Claude Code session rewrites
# it after reading what was saved in the portal's Settings tab).


# ---------------------------------------------------------------- #
# 1. ATR — used throughout as the adaptive distance unit
# ---------------------------------------------------------------- #
def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean()


# ---------------------------------------------------------------- #
# 2. Raw fractal swing points
# ---------------------------------------------------------------- #
def find_swing_points(df: pd.DataFrame, left: int = CIP["swing_left"], right: int = CIP["swing_right"]):
    """
    A bar is a swing high if its high is the max within [i-left, i+right].
    Swing low is symmetric on lows. `right` bars must have elapsed to
    confirm a pivot -- that lag is unavoidable with any swing method.
    Returns two lists of integer positional indices into df.
    """
    highs, lows = df["high"].values, df["low"].values
    n = len(df)
    swing_highs, swing_lows = [], []
    for i in range(left, n - right):
        window_h = highs[i - left:i + right + 1]
        window_l = lows[i - left:i + right + 1]
        if highs[i] == window_h.max() and (window_h == highs[i]).sum() == 1:
            swing_highs.append(i)
        if lows[i] == window_l.min() and (window_l == lows[i]).sum() == 1:
            swing_lows.append(i)
    return swing_highs, swing_lows


# ---------------------------------------------------------------- #
# 3. Cluster swings into zones
# ---------------------------------------------------------------- #
def cluster_zones(df, swing_highs, swing_lows, atr_series,
                   atr_mult: float = CIP["zone_atr_mult"], min_pct: float = CIP["zone_min_pct"]):
    """
    Merge nearby swing prices (highs and lows together) into zones.
    Tolerance = max(min_pct * price, atr_mult * ATR) so it adapts to
    both low/high-priced and low/high-volatility stocks.
    Returns zones sorted by price level, each a dict with:
      level, role ('support'/'resistance'), touches, touch_count,
      first_idx, last_idx
    """
    points = []
    for i in swing_highs:
        points.append({"idx": i, "price": df["high"].iat[i], "type": "high"})
    for i in swing_lows:
        points.append({"idx": i, "price": df["low"].iat[i], "type": "low"})
    points.sort(key=lambda p: p["price"])

    zones = []
    for p in points:
        tol = max(min_pct * p["price"], atr_mult * (atr_series.iat[p["idx"]] or 0))
        placed = False
        for z in zones:
            if abs(z["level"] - p["price"]) <= tol:
                z["touches"].append(p)
                z["level"] = float(np.mean([t["price"] for t in z["touches"]]))
                placed = True
                break
        if not placed:
            zones.append({"level": float(p["price"]), "touches": [p]})

    for z in zones:
        z["touches"].sort(key=lambda t: t["idx"])
        n_high = sum(1 for t in z["touches"] if t["type"] == "high")
        n_low = sum(1 for t in z["touches"] if t["type"] == "low")
        z["role"] = "resistance" if n_high >= n_low else "support"
        z["touch_count"] = len(z["touches"])
        z["first_idx"] = z["touches"][0]["idx"]
        z["last_idx"] = z["touches"][-1]["idx"]

    zones.sort(key=lambda z: z["level"])
    return zones


# ---------------------------------------------------------------- #
# 4. Breakout + retest -> flip detection
# ---------------------------------------------------------------- #
def detect_flips(df, zones, atr_series, breakout_buffer_atr: float = CIP["breakout_buffer_atr"],
                  retest_lookback: int = CIP["retest_lookback"], vol_mult: float = CIP["vol_mult"],
                  confirm_bars: int = CIP["confirm_bars"]):
    """
    For each zone, scan forward for:
      a) a confirmed CLOSE beyond the zone by a buffer (breakout), held
         for `confirm_bars` consecutive closes -- filters out wick-only
         fakeouts
      b) within `retest_lookback` bars after the breakout, price
         re-enters the zone and then closes back in the breakout
         direction (i.e. the level held) -- that confirms the flip
    Returns a list of flip event dicts.
    """
    flips = []
    has_vol = "volume" in df.columns
    avg_vol = df["volume"].rolling(20).mean() if has_vol else None
    n = len(df)

    for z in zones:
        level = z["level"]
        i = z["last_idx"] + 1
        while i < n:
            buf = breakout_buffer_atr * (atr_series.iat[i] or 0)
            up_break = df["close"].iat[i] > level + buf
            down_break = df["close"].iat[i] < level - buf
            if not (up_break or down_break):
                i += 1
                continue

            direction = "up" if up_break else "down"
            confirmed = True
            for k in range(confirm_bars):
                if i + k >= n:
                    confirmed = False
                    break
                c = df["close"].iat[i + k]
                confirmed = confirmed and (c > level + buf if direction == "up" else c < level - buf)
            if not confirmed:
                i += 1
                continue

            vol_ok = True
            if has_vol and not np.isnan(avg_vol.iat[i]):
                vol_ok = df["volume"].iat[i] >= vol_mult * avg_vol.iat[i]

            breakout_idx = i
            retest_end = min(i + retest_lookback, n - 1)
            flip_found_at = None
            for j in range(i + 1, retest_end + 1):
                touched = (df["low"].iat[j] <= level + buf and
                           df["high"].iat[j] >= level - buf)
                if not touched:
                    continue
                holds = (df["close"].iat[j] > level - buf) if direction == "up" \
                    else (df["close"].iat[j] < level + buf)
                if holds:
                    flips.append({
                        "zone_level": level,
                        # role before the break follows from the break direction:
                        # broke upward -> was resistance; broke downward -> was support
                        "original_role": "resistance" if direction == "up" else "support",
                        "new_role": "support" if direction == "up" else "resistance",
                        "breakout_idx": breakout_idx,
                        "retest_idx": j,
                        "touch_count": z["touch_count"],
                        "level_age_bars": breakout_idx - z["first_idx"],
                        "breakout_vol_confirmed": vol_ok,
                    })
                    flip_found_at = j
                break

            # skip ahead until price closes back across the level, so one
            # sustained breakout (and its retest) is reported only once
            i = (flip_found_at if flip_found_at is not None else breakout_idx) + 1
            while i < n and ((df["close"].iat[i] > level) if direction == "up"
                             else (df["close"].iat[i] < level)):
                i += 1
    return flips


# ---------------------------------------------------------------- #
# 5. Score
# ---------------------------------------------------------------- #
def score_flip(flip, total_bars: int, timeframe_weight: float = 1.0,
               vp_confluence: bool = False) -> float:
    """
    Combine touches, breakout volume, level age, timeframe weight and
    (optional) volume-profile confluence (POC/VAH/VAL overlap) into one
    comparable score. Tune the weights against your own back-tests.
    """
    score = 0.0
    # Weights revised after back-testing 450+ symbols: breakout volume was the only
    # component that ranked signals (mainly longs); touch count had no measurable effect.
    score += min(flip["touch_count"], 6) * 2                      # prior touches (small)
    score += 40 if flip["breakout_vol_confirmed"] else 0            # breakout volume
    score += min(flip["level_age_bars"] / max(total_bars, 1), 1) * 20  # level age
    score += 15 if vp_confluence else 0                             # FRVP POC/VAH/VAL overlap
    score *= timeframe_weight                                       # monthly > weekly > daily
    return round(score, 1)
