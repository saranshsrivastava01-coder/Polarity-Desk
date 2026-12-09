"""
weeklysweep.py
------------------------------------------------------------------
"Weekly Liquidity Sweep" -- a weekly screener on the Nifty 500 universe,
meant to be read on Saturday morning, once the week's Friday candle is in.

For each COMPLETED week (Monday-Friday), against the week before it:
  1. Mark the previous week's high (PH) and low (PL).
  2. This week must take liquidity beyond at least one of them:
       week high > PH   ("took the high")   and/or
       week low  < PL   ("took the low")
  3. ...and still CLOSE back inside the previous week's range:
       PL < week close < PH
     Optional stricter variant (a filter in the portal, not a separate scan): the close must sit
     within the previous week's candle BODY, i.e. between its open and close:
       min(prev open, prev close) <= week close <= max(prev open, prev close)
     Every row carries the previous body's bounds and an in_body flag so the portal can switch.

Only completed weeks are evaluated: a week counts as complete from the
Saturday after it, so running this on a Saturday morning (the cron's
Saturday run) gives that week's final list, and any rebuild Monday-Friday
keeps showing the same list until the next Saturday. The still-forming
week is never scanned.

No separate history files: the list for any past week is fully determined
by cached daily bars (outputs/cache/, refreshed by run_screener.py every
run), so build_portal.py recomputes the last N weeks on every build. That
also means past weeks are available from day one, not just from the first
Saturday after this screener was added.

Tracking: each week's list is then followed day by day for TRACK_DAYS trading days after that
week's last trading day -- every stock's daily close as a move from the list week's close, plus
the best (highest high) and worst (lowest low) move so far. The daily cron rebuilds the portal every
morning, so the latest list gains one tracked day per run. Also computed from the cache in
build_portal.py, so it needs no tracker files either.
------------------------------------------------------------------
"""

import datetime as dt
import pandas as pd

from dhan_helper import resample

WEEKS_KEPT = 52      # how many completed weeks of lists the portal shows
CHART_WEEKS = 60     # weekly bars shipped per matched symbol, for the detail chart
TRACK_DAYS = 20      # trading days each list is tracked after its week closes (daily, from the cache)


def week_bins(daily_df: pd.DataFrame) -> pd.DataFrame:
    """Weekly OHLC (bins labelled by their Sunday, as dhan_helper.resample does) plus the
    real last trading day inside each bin."""
    wk = resample(daily_df, "W")
    last_day = daily_df.index.to_series().resample("W").max().reindex(wk.index)
    wk = wk.copy()
    wk["last_day"] = last_day
    return wk


def is_complete(bin_sunday, today: dt.date) -> bool:
    """A week is final from its Saturday onward (Friday's candle has closed)."""
    return today >= (pd.Timestamp(bin_sunday).date() - dt.timedelta(days=1))


def sweep_rows(daily_df: pd.DataFrame, today: dt.date, ref_last_day: dict) -> dict:
    """{bin_sunday: row} for every week in `ref_last_day` (bin Sunday -> the market's last trading
    day that week) where this stock met the rule. A stock whose own data stops short of the
    market's last day that week (e.g. its fetch failed on the Saturday run, so Friday is missing)
    is skipped for that week rather than judged on a partial candle.
    Each row: side, prev_high, prev_low, open, high, low, close, sweep_pct, pos_in_range, wk_chg."""
    wk = week_bins(daily_df)
    out = {}
    for i in range(1, len(wk)):
        sun = wk.index[i]
        if sun not in ref_last_day or not is_complete(sun, today):
            continue
        if wk.iloc[i].last_day < ref_last_day[sun]:
            continue
        p, c = wk.iloc[i - 1], wk.iloc[i]
        # the previous bin must be the calendar week right before (no gap from missing data)
        if (sun - wk.index[i - 1]).days != 7:
            continue
        ph, pl = float(p.high), float(p.low)
        hi, lo, cl = float(c.high), float(c.low), float(c.close)
        took_hi, took_lo = hi > ph, lo < pl
        if not (took_hi or took_lo) or not (pl < cl < ph):
            continue
        body_lo, body_hi = sorted((float(p.open), float(p.close)))
        sweep_hi = hi / ph - 1 if took_hi else 0.0
        sweep_lo = 1 - lo / pl if took_lo else 0.0
        out[sun] = {
            "side": "both" if took_hi and took_lo else "high" if took_hi else "low",
            "prev_high": round(ph, 2), "prev_low": round(pl, 2),
            "open": round(float(c.open), 2), "high": round(hi, 2), "low": round(lo, 2), "close": round(cl, 2),
            "sweep_pct": round(max(sweep_hi, sweep_lo), 4),
            "pos_in_range": round((cl - pl) / (ph - pl), 4) if ph > pl else None,
            "wk_chg": round(cl / float(p.close) - 1, 4),
            "prev_body_low": round(body_lo, 2), "prev_body_high": round(body_hi, 2),
            "in_body": body_lo <= cl <= body_hi,
            "last_day": c.last_day.date().isoformat(),
        }
    return out


def chart_series(daily_df: pd.DataFrame) -> pd.DataFrame:
    """Last CHART_WEEKS weekly OHLC bars, for the portal's detail chart."""
    return week_bins(daily_df).iloc[-CHART_WEEKS:]
