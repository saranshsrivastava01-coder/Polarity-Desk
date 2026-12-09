"""
build_portal.py
------------------------------------------------------------------
Builds portal.html -- one self-contained, interactive page (tables,
charts, back-test lab) from the latest outputs:

  outputs/history/scan_*.csv, mom_*.csv, poshm_*.csv, poshmdaily_*.csv, weeklyrsisma_*.csv -> every kept scan (live +
                                     backfill): screener, overview, scan comparison, follow-through
  price history (cached per symbol in outputs/cache/) -> charts
  outputs/backtest_<tf>_signals.csv + backtest_<tf>.md -> back-test lab
  outputs/tracking/<cip|mom|poshm|poshmdaily|weeklyrsisma>.csv -> day-by-day performance since each signal (tracker.py)

Run after run_screener.py:   python build_portal.py
Then open portal.html in a browser (data is embedded, no server needed).
------------------------------------------------------------------
"""

import os
import re
import ast
import glob
import json
import datetime as dt
import pandas as pd

from sr_flip import atr, find_swing_points, cluster_zones, detect_flips
from dhan_helper import resample, get_sectors
from indicators import rsi as _rsi, sma as _sma
import history
import momentum
import weeklyrsisma
import weeklysweep
import config as cfg
import flows
from run_screener import OUTPUT_DIR
import plog

log = plog.get("portal")

RTS_RSI_N, RTS_SMA_N = 14, 20   # must match backtest_weekly_rsi_trade.py's own constants exactly

HERE = os.path.dirname(os.path.abspath(__file__))
CIP_LONG_ONLY = True          # show only resistance -> support (buy) flips in the portal; history files keep both
BARS = {"D": 160, "W": 130, "M": 60}
TF_NAME = {"D": "daily", "W": "weekly", "M": "monthly"}
EPOCH = dt.date(1970, 1, 1)


def epoch_day(d) -> int:
    return (pd.Timestamp(d).date() - EPOCH).days


def actual_trading_date(daily_df, bucket_date):
    """For a weekly/monthly-resampled CIP breakout/retest date (a period-END label from
    dhan_helper.resample() -- e.g. a Sunday for weekly, a calendar month-end for monthly -- which
    can land on a non-trading day, or, for the still-forming current period, on a date that hasn't
    happened yet), the last REAL trading day at or before that label: the actual date the bar's OHLC
    reflects. Daily-timeframe dates are already real trading days, so this is a no-op for them; only
    weekly/monthly labels ever differ from it. Returns None only if bucket_date predates every
    cached bar (shouldn't happen in practice, since the bucket itself was derived from this data)."""
    idx = daily_df.index
    pos = idx.searchsorted(pd.Timestamp(bucket_date), side="right") - 1
    return idx[pos].date() if pos >= 0 else None


def series_block(daily_df, tf):
    """Price window ending at the latest bar, shared by every scan's signals on this symbol/timeframe."""
    df = {"D": daily_df, "W": resample(daily_df, "W"), "M": resample(daily_df, "ME")}[tf]
    show = df.iloc[-BARS[tf]:]
    return {
        "d": [epoch_day(d) for d in show.index],
        "c": [round(float(v), 2) for v in show["close"]],
        "h": [round(float(v), 2) for v in show["high"]],
        "l": [round(float(v), 2) for v in show["low"]],
    }


def rel_strength_block(daily, sector_of, idx_closes, cap_of, fund, mapping=None, id_field="security_id"):
    """Nifty 500-wide relative strength: every stock's 1-week/1-month price return minus its mapped
    benchmark index's return over the same window (5/21 trading days). Covers the whole universe, not just
    current screener matches -- feeds the dedicated Relative Strength tab. idx_closes is the same
    aligned, ffilled sector-index price DataFrame used to build secidx above. Shared by the domestic
    (default: config.SECTOR_INDEX / "security_id", real NSE indices) and global (config.
    GLOBAL_SECTOR_INDEX / "ticker", iShares global sector ETFs) benchmarks -- same shape, different
    source. See config.py for the sector -> index mapping, and why some sectors fall back to a
    broader proxy."""
    mapping = cfg.SECTOR_INDEX if mapping is None else mapping
    rows = []
    for sym, df in daily.items():
        sec = sector_of.get(sym)
        info = mapping.get(sec) if sec else None
        if not info or info[id_field] not in idx_closes.columns:
            continue
        c = df["close"][~df.index.duplicated(keep="last")]
        ic = idx_closes[info[id_field]].dropna()
        if len(c) < 22 or len(ic) < 22:
            continue
        rs = {}
        for key, d in (("w", 5), ("m", 21)):
            stock_ret = c.iloc[-1] / c.iloc[-1 - d] - 1
            idx_ret = ic.iloc[-1] / ic.iloc[-1 - d] - 1
            rs[key] = round(float(stock_ret - idx_ret), 4)
        rows.append([sym, sec, info["index"], cap_of.get(sym), round(float(c.iloc[-1]), 2),
                     rs["w"], rs["m"], (fund.get(sym) or {}).get("score")])
    rows.sort(key=lambda r: r[6] if r[6] is not None else -999, reverse=True)
    return rows


def build_secidx(idx_dir, mapping, id_field, names, window=161):
    """Builds a {"d":[...], "s":[[...] or None, ...]} rebased-to-100 index-per-sector block (one price
    series per portal sector, aligned to a shared date axis) from cached price pickles in idx_dir,
    keyed by mapping[sector][id_field]. Shared by the domestic (SECTOR_INDEX/"security_id", real NSE
    indices) and global (GLOBAL_SECTOR_INDEX/"ticker", iShares global sector ETFs) benchmarks -- same
    output shape, same consumers (Sectors tab charts, Overview's sector chart, RS vs Sector columns),
    only where the numbers come from differs. Returns (secidx, idx_closes) -- idx_closes is reused by
    rel_strength_block for the same universe."""
    idx_cache = {}
    for sid in {v[id_field] for v in mapping.values()}:
        p = os.path.join(idx_dir, f"{sid}.pkl")
        if os.path.exists(p):
            idx_cache[sid] = pd.read_pickle(p)
    idx_closes = pd.DataFrame({sid: df["close"][~df.index.duplicated(keep="last")]
                               for sid, df in idx_cache.items()}).sort_index().ffill().iloc[-window:]
    sec_idx_series = []
    for name in names:
        info = mapping.get(name)
        sid = info[id_field] if info else None
        c = idx_closes[sid].dropna() if sid in idx_closes.columns else pd.Series(dtype=float)
        if len(c) < 3:
            sec_idx_series.append(None)
            continue
        rebased = (c / c.iloc[0] * 100).reindex(idx_closes.index).ffill()
        sec_idx_series.append([None if pd.isna(v) else round(float(v), 2) for v in rebased])
    secidx = {"d": [epoch_day(d) for d in idx_closes.index], "s": sec_idx_series}
    return secidx, idx_closes


def backtest_block(tf):
    csv = os.path.join(OUTPUT_DIR, f"backtest_{tf}_signals.csv")
    md = os.path.join(OUTPUT_DIR, f"backtest_{tf}.md")
    if not (os.path.exists(csv) and os.path.exists(md)):
        return None
    r = pd.read_csv(csv)
    if CIP_LONG_ONLY:
        r = r[r["dir"] == 1]
    total = len(r)
    if total > 50000:                      # keep the page light: random sample, same distribution
        r = r.sample(50000, random_state=0)
    hs = sorted(int(c[1:]) for c in r.columns if re.fullmatch(r"r\d+", c))
    base = {}
    for m in re.finditer(r"^\| (\d+) bars \| \d+ \| [-\d.]+% \| [\d.]+% \| ([-\d.]+)% \| ([\d.]+)% \|", open(md).read(), re.M):
        base[int(m.group(1))] = [float(m.group(2)) / 100, float(m.group(3)) / 100]
    rows = []
    for x in r.itertuples(index=False):
        row = [int(x.dir), float(x.score), int(bool(x.vol)), int(x.touches)]
        for h in hs:
            v = getattr(x, f"r{h}")
            row.append(None if pd.isna(v) else round(float(v), 4))
        rows.append(row)
    return {"h": hs, "base": base, "rows": rows, "symbols": int(r.symbol.nunique()), "total": total}


def tracking_block(scans):
    """Latest state of every tracked signal (tracker.py), for the Tracking tab -- points as flat
    [signal_id, day_n, pct_move, track_date] quads (cheap to re-group client side) plus a
    signal_id -> meta lookup so symbol/date/etc. aren't repeated on every row. meta is always
    [symbol, <strategy-specific extra column(s)>, entry_close, signal_date] -- symbol first and
    entry_close/signal_date last, so the portal can pull those by fixed position (0, and the last
    two) regardless of how many extra columns a strategy carries in between (CIP carries two:
    timeframe and vol_confirmed; the others carry one).

    scans: the same CIP "scan" history Screener-CIP is built from (history.load_scans()), used
    below to backfill vol_confirmed for signals tracked before that column existed in tracker.py
    -- otherwise Tracking-CIP would show "unknown" for those rows while Screener-CIP, which
    recomputes vol_confirmed fresh from this same scan history on every load, shows a definite
    yes/no for the very same signal. Both views should agree, not just eventually converge once
    those old rows roll off the 20-day tracking window."""
    meta_cols = {"cip": ["symbol", "timeframe", "vol_confirmed"], "mom": ["symbol", "strategy"],
                 "poshm": ["symbol", "cap"], "poshmdaily": ["symbol", "cap"], "weeklyrsisma": ["symbol", "cap"]}
    window = {"cip": 20, "mom": 20, "poshm": 60, "poshmdaily": 20, "weeklyrsisma": 60}
    def clean(col, v):   # NaN (older rows predating a META_COLS addition) -> JSON null, not a raw NaN token;
        if pd.isna(v):   # vol_confirmed -> plain 0/1, matching how the main CIP scan rows encode it (see below)
            return None
        return int(bool(v)) if col == "vol_confirmed" else v
    # signal_id -> vol_confirmed, from every kept CIP scan -- signal_id there is built exactly like
    # tracker.py's own f"{symbol}|{timeframe}|{retest_date}|{level}", so this can be keyed straight off it.
    vol_by_id = {}
    for sc in scans:
        for r in sc["df"].itertuples(index=False):
            if pd.notna(r.vol_confirmed):
                vol_by_id[f"{r.symbol}|{r.timeframe}|{r.retest_date}|{r.level}"] = int(bool(r.vol_confirmed))
    out = {}
    for strat, cols in meta_cols.items():
        path = os.path.join(OUTPUT_DIR, "tracking", f"{strat}.csv")
        if not os.path.exists(path):
            out[strat] = {"pts": [], "meta": {}, "window": window[strat]}
            continue
        df = pd.read_csv(path)
        for c in cols:                          # same schema-migration guard as tracker.py's update(): a
            if c not in df.columns:              # META_COLS addition means the file on disk may predate the
                df[c] = None                     # column entirely, before the next tracker.update() run adds it
        pts = [[r.signal_id, int(r.day_n), round(float(r.pct_move), 4), r.track_date]
               for r in df.itertuples(index=False)]
        meta = {}
        for r in df.drop_duplicates("signal_id").itertuples(index=False):
            vals = [clean(c, getattr(r, c)) for c in cols]
            if strat == "cip" and vals[2] is None:
                vals[2] = vol_by_id.get(r.signal_id)
            meta[r.signal_id] = vals + [r.entry_close, r.signal_date]
        out[strat] = {"pts": pts, "meta": meta, "window": window[strat]}
    return out


def weekly_consistency_rows(wrs_by_day, fund_by_day):
    """Group Weekly RSI-SMA's daily scans by ISO week (Monday-anchored). For each week, one row
    per symbol that matched on any scanned day that week: how many of that week's scanned days it
    held (out of how many were scanned that week), and its most recent values that week for
    display -- the "final weekly list" is just this filtered, in the portal, to rows where days
    matched == days scanned. A week is "complete" once it has 5 scanned days or a newer week has
    already started; until then its ratio can still change as the week continues."""
    weeks = {}   # monday date -> {"days": set(date), "sym": {symbol: {...latest values..., "n": int}}}
    for day, df in sorted(wrs_by_day.items()):
        monday = day - dt.timedelta(days=day.weekday())
        wk = weeks.setdefault(monday, {"days": set(), "sym": {}})
        wk["days"].add(day)
        dayfund = fund_by_day.get(day, {})
        for r in df.itertuples(index=False):
            s = wk["sym"].setdefault(r.symbol, {"n": 0})
            s["n"] += 1                       # later days overwrite earlier ones below, since wrs_by_day is
            s.update(cap=r.cap, rsi_w=r.rsi_w, close=r.close, sma_w=r.sma_w,   # sorted ascending -- so by the
                     dist_abs=r.dist_abs, dist_pct=r.dist_pct, fund=dayfund.get(r.symbol))   # time the week's
    mondays = sorted(weeks)                                                                  # loop finishes,
    out = []                                                                                  # each symbol
    for idx, monday in enumerate(mondays):                                                    # holds its most
        wk = weeks[monday]                                                                    # recent values
        total = len(wk["days"])
        complete = total >= 5 or idx < len(mondays) - 1
        rows = [[sym, v["cap"], v["n"], total, v["rsi_w"], v["close"], v["sma_w"], v["dist_abs"],
                 v["dist_pct"], v["fund"]] for sym, v in wk["sym"].items()]
        out.append({"week": monday.isoformat(), "days": total, "complete": complete, "rows": rows})
    return out


def poshmdaily_weekly_rows(phd_by_day, fund_by_day):
    """Group POS-HM Daily's daily scans by ISO week (Monday-anchored) -- same idea as
    weekly_consistency_rows() above for Weekly RSI-SMA, but for POS-HM Daily's own daily-basis rule
    and field set (rsi_d/wr_d/cci_d, not rsi_w/sma_w/dist). For each week, one row per symbol that
    matched on any scanned day that week: how many of that week's scanned days it held (out of how
    many were scanned), and its most recent values that week for display -- the "final weekly list"
    is this filtered to rows where days matched == days scanned. A week is "complete" once it has 5
    scanned days or a newer week has already started. Feeds poshmdaily_monthly_rows() below."""
    weeks = {}   # monday date -> {"days": set(date), "sym": {symbol: {...latest values..., "n": int}}}
    for day, df in sorted(phd_by_day.items()):
        monday = day - dt.timedelta(days=day.weekday())
        wk = weeks.setdefault(monday, {"days": set(), "sym": {}})
        wk["days"].add(day)
        dayfund = fund_by_day.get(day, {})
        for r in df.itertuples(index=False):
            s = wk["sym"].setdefault(r.symbol, {"n": 0})
            s["n"] += 1
            s.update(cap=r.cap, rsi_d=r.rsi_d, wr_d=r.wr_d, cci_d=r.cci_d, close=r.close, fund=dayfund.get(r.symbol))
    mondays = sorted(weeks)
    out = []
    for idx, monday in enumerate(mondays):
        wk = weeks[monday]
        total = len(wk["days"])
        complete = total >= 5 or idx < len(mondays) - 1
        rows = [[sym, v["cap"], v["n"], total, v["rsi_d"], v["wr_d"], v["cci_d"], v["close"], v["fund"]]
                for sym, v in wk["sym"].items()]
        out.append({"week": monday.isoformat(), "days": total, "complete": complete, "rows": rows})
    return out


def agfs_poshm_weekly_rows(mom_by_day, poshm_by_day, fund_by_day):
    """Stocks on BOTH the AGFS list (GFS/AGFS screen, strategy == "AGFS" only) and the POS-HM list
    (weekly-bar POS-HM, not POS-HM Daily) on the same scan day, grouped by ISO week (Monday-anchored)
    exactly like weekly_consistency_rows(). Only days where BOTH screens have a kept scan count -- so
    the rollup starts at the first POS-HM scan (2026-09-21), even though AGFS history goes back further.
    "Final list" for a week = held in both on every scanned day of it. A week is "complete" once it has
    5 scanned days or a newer week has already started.
    Row: [symbol, cap, n(daysInBoth), total(daysScanned), rsi_d, rsi_w, wr_w, cci_w, close, fund, days]
    where days is the list of ISO dates it was in both, and values are from its latest such day."""
    weeks = {}
    for day in sorted(set(mom_by_day) & set(poshm_by_day)):
        mdf, pdf = mom_by_day[day], poshm_by_day[day]
        agfs = {r.symbol: r for r in mdf.itertuples(index=False) if r.strategy == "AGFS"}
        monday = day - dt.timedelta(days=day.weekday())
        wk = weeks.setdefault(monday, {"days": set(), "sym": {}})
        wk["days"].add(day)
        dayfund = fund_by_day.get(day, {})
        for r in pdf.itertuples(index=False):
            a = agfs.get(r.symbol)
            if a is None:
                continue
            s = wk["sym"].setdefault(r.symbol, {"n": 0, "days": []})
            s["n"] += 1
            s["days"].append(day.isoformat())
            s.update(cap=r.cap, rsi_d=a.rsi_d, rsi_w=r.rsi_w, wr_w=r.wr_w, cci_w=r.cci_w, close=r.close,
                     fund=dayfund.get(r.symbol))
    mondays = sorted(weeks)
    out = []
    for idx, monday in enumerate(mondays):
        wk = weeks[monday]
        total = len(wk["days"])
        complete = total >= 5 or idx < len(mondays) - 1
        rows = [[sym, v["cap"], v["n"], total, v["rsi_d"], v["rsi_w"], v["wr_w"], v["cci_w"], v["close"], v["fund"],
                 v["days"]] for sym, v in wk["sym"].items()]
        out.append({"week": monday.isoformat(), "days": total, "dates": sorted(d.isoformat() for d in wk["days"]),
                    "complete": complete, "rows": rows})
    return out


def poshmdaily_monthly_rows(weekly_rows):
    """Group POS-HM Daily's own weekly rollup (poshmdaily_weekly_rows above) by calendar month --
    the Monday of each week decides which month it belongs to. A stock makes a month's "final list"
    only if it was on the FINAL list (held every scanned day) of EVERY complete week assigned to
    that month -- a stricter, month-long version of the weekly rollup's own "held every day" idea.
    A month is "complete" once every week assigned to it has itself finished. Row shape matches
    poshmdaily_weekly_rows()'s, except "n"/the 4th field now count WEEKS held / complete weeks in
    the month, not days."""
    months = {}   # "YYYY-MM" -> {"weeks": [complete: bool, ...], "sym": {symbol: {...latest values..., "n": int}}}
    for wk in weekly_rows:
        monday = dt.date.fromisoformat(wk["week"])
        key = monday.strftime("%Y-%m")
        m = months.setdefault(key, {"weeks": [], "sym": {}})
        m["weeks"].append(wk["complete"])
        if not wk["complete"]:
            continue
        final_syms = {r[0] for r in wk["rows"] if r[2] == r[3]}   # held every scanned day that week
        for r in wk["rows"]:
            sym = r[0]
            if sym not in final_syms:
                continue
            s = m["sym"].setdefault(sym, {"n": 0})
            s["n"] += 1
            s.update(cap=r[1], rsi_d=r[4], wr_d=r[5], cci_d=r[6], close=r[7], fund=r[8])
    out = []
    for key in sorted(months):
        m = months[key]
        total_weeks = len(m["weeks"])
        complete_weeks = sum(m["weeks"])
        month_complete = total_weeks > 0 and complete_weeks == total_weeks
        rows = [[sym, v["cap"], v["n"], complete_weeks, v["rsi_d"], v["wr_d"], v["cci_d"], v["close"], v["fund"]]
                for sym, v in m["sym"].items()]
        out.append({"month": key, "weeks": complete_weeks, "complete": month_complete, "rows": rows})
    return out


def poshmdaily_yearly_rows(monthly_rows):
    """Group POS-HM Daily's own monthly rollup (poshmdaily_monthly_rows above) by calendar year --
    one level up again, same idea. A stock makes a year's "final list" only if it was on the FINAL
    list (held every complete week) of EVERY complete month assigned to that year. A year is
    "complete" once every month assigned to it has itself finished. Row shape matches
    poshmdaily_monthly_rows()'s, except "n"/the 4th field now count MONTHS held / complete months in
    the year, not weeks."""
    years = {}   # "YYYY" -> {"months": [complete: bool, ...], "sym": {symbol: {...latest values..., "n": int}}}
    for mo in monthly_rows:
        year = mo["month"][:4]
        y = years.setdefault(year, {"months": [], "sym": {}})
        y["months"].append(mo["complete"])
        if not mo["complete"]:
            continue
        final_syms = {r[0] for r in mo["rows"] if r[2] == r[3]}   # made the final list every complete week that month
        for r in mo["rows"]:
            sym = r[0]
            if sym not in final_syms:
                continue
            s = y["sym"].setdefault(sym, {"n": 0})
            s["n"] += 1
            s.update(cap=r[1], rsi_d=r[4], wr_d=r[5], cci_d=r[6], close=r[7], fund=r[8])
    out = []
    for year in sorted(years):
        y = years[year]
        total_months = len(y["months"])
        complete_months = sum(y["months"])
        year_complete = total_months > 0 and complete_months == total_months
        rows = [[sym, v["cap"], v["n"], complete_months, v["rsi_d"], v["wr_d"], v["cci_d"], v["close"], v["fund"]]
                for sym, v in y["sym"].items()]
        out.append({"year": year, "months": complete_months, "complete": year_complete, "rows": rows})
    return out


def mom_backtest_block():
    ev, base = os.path.join(OUTPUT_DIR, "backtest_mom_events.csv"), os.path.join(OUTPUT_DIR, "backtest_mom_base.json")
    if not (os.path.exists(ev) and os.path.exists(base)):
        return None
    r = pd.read_csv(ev)
    total = {s: int((r.strategy == s).sum()) for s in momentum.STRATEGIES}
    if len(r) > 40000:
        r = r.sample(40000, random_state=0)
    rows = [[1 if x.strategy == "GFS" else 2, round(x.rsi_d, 1), round(x.rsi_w, 1), round(x.rsi_m, 1),
             round(x.ema_dist, 4), round(x.wk_chg, 4)] +
            [None if pd.isna(v) else round(float(v), 4) for v in (x.r5, x.r10, x.r20)]
            for x in r.itertuples(index=False)]
    b = json.load(open(base))
    return {"h": [5, 10, 20], "base": {k: v for k, v in b.items()}, "rows": rows, "total": total}


def simple_backtest_block(name, h_list):
    """Loads one of backtest_simple.py's outputs (POS-HM, POS-HM Daily, Weekly RSI-SMA) into the same {h, base, rows, total} shape mom_backtest_block() uses,
    so the portal's Lab tab can render all of them with one generic renderer. rows = [[band metric,
    r_h0, r_h1, r_h2], ...] -- band metric is whatever backtest_simple.py picked as that strategy's
    single most relevant number (weekly RSI, beta, or MACD histogram)."""
    ev, base = os.path.join(OUTPUT_DIR, f"backtest_{name}_events.csv"), os.path.join(OUTPUT_DIR, f"backtest_{name}_base.json")
    if not (os.path.exists(ev) and os.path.exists(base)):
        return None
    r = pd.read_csv(ev)
    total = len(r)
    if len(r) > 40000:
        r = r.sample(40000, random_state=0)
    rcols = [f"r{h}" for h in h_list]
    rows = [[round(float(x.band), 4)] + [None if pd.isna(getattr(x, c)) else round(float(getattr(x, c)), 4) for c in rcols]
            for x in r.itertuples(index=False)]
    b = json.load(open(base))
    return {"h": h_list, "base": {k: v for k, v in b.items()}, "rows": rows, "total": total}


def shareholding_block(universe):
    """FII / DII tab: per-stock quarterly FII, DII and promoter % from outputs/shareholding.csv
    (written by dhan_helper.get_market_caps from the same Screener.in pages as the market caps).
    Rows are [symbol, quarters, fii, dii, promoters], oldest quarter first. None if the file
    doesn't exist yet -- the tab then says so instead of showing an empty table."""
    path = os.path.join(OUTPUT_DIR, "shareholding.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    rows = [[r.symbol, json.loads(r.quarters), json.loads(r.fii), json.loads(r.dii), json.loads(r.promoters)]
            for r in df.itertuples(index=False) if r.symbol in universe]
    asof = dt.datetime.fromtimestamp(os.path.getmtime(path)).date().isoformat()
    return {"asof": asof, "rows": rows}


FLOW_COLS = ["date", "fpi_buy", "fpi_sell", "fpi_net", "fpi_primary_net", "dii_buy", "dii_sell", "dii_net",
             "dii_mf_net", "dii_ins_net", "dii_bank_net", "dii_aif_net", "dii_oth_net"]
DEALS_DAYS = 180   # deal history kept in the page (outputs/deals.csv keeps everything)


def flows_block():
    """FII / DII tab's daily flows: rows in FLOW_COLS order (Rs crore, None where a source had no
    data that day -- DII history starts later than FPI's, see flows.py). None if never fetched."""
    if not os.path.exists(flows.FLOWS_CSV):
        return None
    df = pd.read_csv(flows.FLOWS_CSV).reindex(columns=FLOW_COLS)
    return {"cols": FLOW_COLS, "rows": [[None if pd.isna(v) else v for v in r] for r in df.itertuples(index=False)]}


def deals_block(universe):
    """FII / DII tab's bulk + block deals, last DEALS_DAYS days: [date, kind, symbol, security, client,
    side, qty, price, investor type (flows.classify_client), in Nifty 500 (0/1)]."""
    if not os.path.exists(flows.DEALS_CSV):
        return None
    df = pd.read_csv(flows.DEALS_CSV)
    if df.empty:
        return {"rows": []}
    cutoff = (pd.to_datetime(df["date"]).max() - pd.Timedelta(days=DEALS_DAYS)).date().isoformat()
    df = df[df["date"] >= cutoff]
    return {"rows": [[r.date, r.kind, r.symbol, r.security, r.client, r.side, int(r.qty), float(r.price),
                      flows.classify_client(r.client), int(r.symbol in universe)] for r in df.itertuples(index=False)]}


def rsi_trade_block():
    """New tab: a trade-by-trade simulation of the custom "Weekly RSI Trade" strategy (large-cap only --
    weekly RSI(14) > 60 on a completed week -> buy at the following Monday's open -> sell at the close
    of the first day price falls below the governing 20-week SMA, checked daily). Loads
    backtest_weekly_rsi_trade.py's own output CSV -- a genuinely different exercise from the "Weekly
    RSI-SMA" screener/backtest elsewhere in this portal (different SMA period, a trailing-stop exit
    instead of a same-day filter, variable holding periods instead of a fixed horizon), so it gets its
    own data block and its own tab rather than folding into simple_backtest_block()'s fixed-horizon shape."""
    path = os.path.join(OUTPUT_DIR, "backtest_weekly_rsi_trade.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    trades = [[r.symbol, epoch_day(pd.Timestamp(r.entry_date)), round(float(r.entry_price), 2),
               epoch_day(pd.Timestamp(r.exit_date)), round(float(r.exit_price), 2), int(r.holding_days),
               round(float(r.return_pct), 4), bool(r.still_open)]
              for r in df.itertuples(index=False)]
    if len(df):
        closed = df[~df.still_open]
        summary = {"n": len(df), "closed": int(len(closed)), "open": int(len(df) - len(closed)),
                   "win": round(float((df.return_pct > 0).mean()), 4),
                   "mean": round(float(df.return_pct.mean()), 4), "median": round(float(df.return_pct.median()), 4),
                   "avgHold": round(float(df.holding_days.mean()), 1),
                   "best": round(float(df.return_pct.max()), 4), "worst": round(float(df.return_pct.min()), 4)}
    else:
        summary = {"n": 0, "closed": 0, "open": 0, "win": None, "mean": None, "median": None, "avgHold": None,
                   "best": None, "worst": None}
    return {"trades": trades, "summary": summary}


def rts_series_block(daily, symbols):
    """Weekly close/SMA(20)/RSI(14) series for the RSI Trade Sim detail chart -- same indicators and
    same resample() convention backtest_weekly_rsi_trade.py itself uses, computed fresh here since this
    strategy's 20-week SMA differs from weeklyrsisma.py's 10-week SMA (so wrsseries can't be reused)."""
    out = {}
    for sym in sorted(symbols):
        if sym not in daily:
            continue
        wk = resample(daily[sym], "W").iloc[-160:]
        if wk.empty:
            continue
        rsi_w, sma_w = _rsi(wk["close"], RTS_RSI_N), _sma(wk["close"], RTS_SMA_N)
        out[sym] = {"d": [epoch_day(d) for d in wk.index], "c": [round(float(v), 2) for v in wk["close"]],
                    "s": [None if pd.isna(v) else round(float(v), 2) for v in sma_w],
                    "r": [None if pd.isna(v) else round(float(v), 1) for v in rsi_w]}
    return out


def weekly_sweep_block(daily, cap_of, today=None):
    """Weekly Liquidity Sweep (weeklysweep.py) for the last WEEKS_KEPT completed weeks, recomputed
    from the cached daily bars on every build -- see that module's docstring for the rule and why no
    history files are kept. Returns (weeks, series):
      weeks  = [{week: Monday iso, end: market's last trading day iso, n_scanned,
                 rows: [[symbol, cap, side, prev_high, prev_low, open, high, low, close,
                         sweep_pct, pos_in_range, wk_chg, prev_body_low, prev_body_high, in_body(0/1)]]}],
                 oldest first
      series = {symbol: {d, o, h, l, c}} last CHART_WEEKS weekly bars, for matched symbols only.
    Each week also carries its daily tracking (weeklysweep.TRACK_DAYS trading days after the week):
      tdays  = [epoch day, ...] market trading days tracked so far (0..TRACK_DAYS)
      and every row gains [moves, best, worst]: moves[i] = close on tdays[i] / week close - 1 (None if
      that stock has no bar that day), best/worst = highest high / lowest low over the tracked days,
      as a move from the week close (None until a day has been tracked)."""
    today = today or dt.date.today()
    bins = {s: weeklysweep.week_bins(d) for s, d in daily.items() if not d.empty}
    # market's last trading day per week = the most common last day across the universe (robust to a
    # stray special-session bar on one symbol, or a few symbols whose fetch failed)
    per_week = {}
    for wk in bins.values():
        for sun, ld in wk["last_day"].items():
            per_week.setdefault(sun, []).append(ld)
    complete = sorted(sun for sun in per_week if weeklysweep.is_complete(sun, today))[-weeklysweep.WEEKS_KEPT:]
    ref = {sun: pd.Series(per_week[sun]).mode().iloc[0] for sun in complete}
    by_week = {sun: [] for sun in complete}
    n_scanned = {sun: 0 for sun in complete}
    matched = set()
    for sym, d in sorted(daily.items()):
        if d.empty:
            continue
        wk = bins[sym]
        for sun in complete:
            if sun in wk.index and wk.at[sun, "last_day"] >= ref[sun]:
                n_scanned[sun] += 1
        for sun, r in weeklysweep.sweep_rows(d, today, ref).items():
            by_week[sun].append([sym, cap_of.get(sym), r["side"], r["prev_high"], r["prev_low"], r["open"],
                                 r["high"], r["low"], r["close"], r["sweep_pct"], r["pos_in_range"], r["wk_chg"],
                                 r["prev_body_low"], r["prev_body_high"], int(r["in_body"])])
            matched.add(sym)
    # daily tracking after each list week: market trading days = dates at least half the universe has
    day_count = {}
    for d in daily.values():
        for ts in d.index:
            day_count[ts] = day_count.get(ts, 0) + 1
    half = len(daily) / 2
    tdays_all = sorted(ts for ts, n in day_count.items() if n >= half)
    for sun in complete:
        after = [ts for ts in tdays_all if ts > ref[sun]][:weeklysweep.TRACK_DAYS]
        for row in by_week[sun]:
            d, wclose = daily[row[0]], row[8]
            d = d[~d.index.duplicated(keep="last")]   # a few caches carry a repeated date
            moves, hi, lo = [], None, None
            for ts in after:
                if ts in d.index:
                    b = d.loc[ts]
                    moves.append(round(float(b.close) / wclose - 1, 4))
                    hi = float(b.high) if hi is None else max(hi, float(b.high))
                    lo = float(b.low) if lo is None else min(lo, float(b.low))
                else:
                    moves.append(None)
            row += [moves, None if hi is None else round(hi / wclose - 1, 4),
                    None if lo is None else round(lo / wclose - 1, 4)]
        by_week[sun] = (by_week[sun], [epoch_day(ts) for ts in after])
    weeks = [{"week": (pd.Timestamp(sun) - pd.Timedelta(days=6)).date().isoformat(),
              "end": pd.Timestamp(ref[sun]).date().isoformat(), "n_scanned": n_scanned[sun],
              "tdays": by_week[sun][1],
              "rows": sorted(by_week[sun][0], key=lambda r: -r[9])} for sun in complete]
    series = {}
    for sym in sorted(matched):
        w = weeklysweep.chart_series(daily[sym])
        series[sym] = {"d": [epoch_day(x) for x in w.index], "o": [round(float(v), 2) for v in w.open],
                       "h": [round(float(v), 2) for v in w.high], "l": [round(float(v), 2) for v in w.low],
                       "c": [round(float(v), 2) for v in w.close]}
    return weeks, series


def main():
    scans = history.load_scans()
    if not scans:
        raise SystemExit("No scans in outputs/history/ -- run run_screener.py or backfill.py first.")
    cache = os.path.join(OUTPUT_DIR, "cache")
    daily = {f[:-4]: pd.read_pickle(os.path.join(cache, f)) for f in os.listdir(cache) if f.endswith(".pkl")}
    closes = {s: d["close"] for s, d in daily.items()}
    last_close = {s: float(c.iat[-1]) for s, c in closes.items()}

    def close_asof(sym, day):
        c = closes[sym].loc[: pd.Timestamp(day) + pd.Timedelta(hours=23)]
        return float(c.iat[-1]) if len(c) else None

    sector_of = get_sectors()
    # symbol -> "large"/"mid"/"small" by actual market cap in Rs crore (see dhan_helper.classify_cap),
    # whole universe (not just POS-HM/Weekly RSI-SMA/etc matches). Read straight from run_screener.py's
    # cache rather than get_market_caps(), which hits Screener.in over the network for ~20-25 minutes --
    # build_portal.py otherwise runs entirely offline from cached/history data, no need for that here.
    cap_cache = os.path.join(OUTPUT_DIR, "market_caps.csv")
    cap_of = dict(zip(*(pd.read_csv(cap_cache)[c] for c in ("symbol", "cap")))) if os.path.exists(cap_cache) else {}
    names = sorted(set(sector_of.values()))
    sec_idx = {n: i for i, n in enumerate(names)}
    inds = {s: momentum.indicators(d) for s, d in daily.items()}
    mom_by_day = {sc["asof"]: sc["df"] for sc in history.load_scans("mom")}
    poshm_by_day = {sc["asof"]: sc["df"] for sc in history.load_scans("poshm")}
    poshmdaily_by_day = {sc["asof"]: sc["df"] for sc in history.load_scans("poshmdaily")}
    wrs_by_day = {sc["asof"]: sc["df"] for sc in history.load_scans("weeklyrsisma")}
    fund_scans = history.load_scans("fund")
    fund_by_day = {sc["asof"]: {r.symbol: r.score for r in sc["df"].itertuples(index=False)} for sc in fund_scans}
    mneed, wrsneed = set(), set()

    out_scans, need = [], set()
    for k, sc in enumerate(scans):
        day, df = sc["asof"], sc["df"]
        latest = k == len(scans) - 1
        rows = []
        for r in df.itertuples(index=False):
            if r.symbol not in daily:
                continue
            tf = r.timeframe[0].upper()
            px = close_asof(r.symbol, day)
            if px is None:
                continue
            sign = 1 if r.flip.endswith("support") else -1          # resistance->support = long
            if CIP_LONG_ONLY and sign == -1:
                continue
            fwd = None if latest else round(sign * (last_close[r.symbol] / px - 1), 4)
            retest_actual = actual_trading_date(daily[r.symbol], r.retest_date)   # real trading day the
            rows.append([r.symbol, tf, r.level, "rs" if sign == 1 else "sr", r.score, int(r.touches),         # retest bar
                         int(bool(r.vol_confirmed)), epoch_day(r.breakout_date), epoch_day(r.retest_date),     # reflects --
                         round(px, 2), fwd, epoch_day(retest_actual) if retest_actual else None])              # see its docstring
            need.add((r.symbol, tf))
        # average move of the whole universe from this scan date to now (the "market drift" to beat)
        drift = None
        if not latest:
            moves = [last_close[s] / p - 1 for s in closes if (p := close_asof(s, day))]
            drift = round(sum(moves) / len(moves), 4) if moves else None
        # GFS / AGFS matches for the same date (kept history), with the move since then
        mom = []
        mdf = mom_by_day.get(day)
        dayfund = fund_by_day.get(day, {})
        for r in (mdf.itertuples(index=False) if mdf is not None else []):
            if r.symbol not in daily:
                continue
            fwd = None if latest else round(last_close[r.symbol] / r.close - 1, 4)
            mom.append([r.symbol, 1 if r.strategy == "GFS" else 2, r.rsi_d, r.rsi_w, r.rsi_m, r.close,
                        r.ema20, r.wk_chg, fwd, dayfund.get(r.symbol)])
            mneed.add(r.symbol)
            need.add((r.symbol, "D"))    # daily series (for "lowest since first scanned") -- shared `series` dict
        # POS-HM matches for the same date (kept history), with the move since then
        pos = []
        pdf = poshm_by_day.get(day)
        for r in (pdf.itertuples(index=False) if pdf is not None else []):
            if r.symbol not in daily:
                continue
            fwd = None if latest else round(last_close[r.symbol] / r.close - 1, 4)
            pos.append([r.symbol, r.cap, r.rsi_w, r.wr_w, r.cci_w, r.close, fwd, dayfund.get(r.symbol)])
            need.add((r.symbol, "W"))    # weekly series for the POS-HM chart, via the same `series` dict as CIP
            need.add((r.symbol, "D"))    # daily series (for "lowest since first scanned")
        # POS-HM Daily matches for the same date (kept history), with the move since then
        phd = []
        phddf = poshmdaily_by_day.get(day)
        for r in (phddf.itertuples(index=False) if phddf is not None else []):
            if r.symbol not in daily:
                continue
            fwd = None if latest else round(last_close[r.symbol] / r.close - 1, 4)
            phd.append([r.symbol, r.cap, r.rsi_d, r.wr_d, r.cci_d, r.close, fwd, dayfund.get(r.symbol)])
            need.add((r.symbol, "D"))    # daily series for the POS-HM Daily chart, via the same `series` dict as CIP
        # Weekly RSI-SMA matches for the same date (kept history), with the move since then
        wrs = []
        wrsdf = wrs_by_day.get(day)
        for r in (wrsdf.itertuples(index=False) if wrsdf is not None else []):
            if r.symbol not in daily:
                continue
            fwd = None if latest else round(last_close[r.symbol] / r.close - 1, 4)
            wrs.append([r.symbol, r.cap, r.rsi_w, r.close, r.sma_w, r.dist_abs, r.dist_pct,
                        fwd, dayfund.get(r.symbol)])
            wrsneed.add(r.symbol)
            need.add((r.symbol, "D"))    # daily series (for "lowest since first scanned")
        # sector strength across the whole universe on that date: breadth of the trend, not just scan hits
        sec_stats = {}
        for sym, ind in inds.items():
            if pd.Timestamp(day) not in ind.index:
                continue
            x = ind.loc[pd.Timestamp(day)]
            if pd.isna(x.rsi_w):
                continue
            a = sec_stats.setdefault(sec_idx[sector_of.get(sym, "Other")] if sym in sector_of else -1, [0, 0, 0, 0.0])
            a[0] += 1; a[1] += int(x.close > x.ema20); a[2] += int(x.rsi_w > 60); a[3] += float(x.rsi_w)
        sec = {k: [v[0], round(v[1] / v[0] * 100, 1), round(v[2] / v[0] * 100, 1), round(v[3] / v[0], 1)]
               for k, v in sec_stats.items() if k >= 0 and v[0]}
        out_scans.append({"d": day.isoformat(), "src": sc["source"], "t": sc["time"], "drift": drift, "sigs": rows,
                          "mom": mom, "pos": pos, "phd": phd, "wrs": wrs, "sec": sec})
        log.info("scan %s (%s): %d signals", day, sc["source"], len(rows))

    series = {f"{sym}|{tf}": series_block(daily[sym], tf) for sym, tf in sorted(need)}
    # Sector index: the REAL NSE sector index each portal sector is benchmarked to (config.SECTOR_INDEX,
    # fetched by run_screener.py into outputs/sector_idx/<security_id>.pkl), rebased to 100 over the
    # last ~160 trading days -- replaces the old synthetic equal-weighted-basket index. Same output
    # shape as before (one price series per portal sector, aligned to a shared date axis), so every
    # existing consumer (Sectors tab charts, Overview's sector chart, the RS vs Sector columns) needs
    # no changes -- only where the numbers come from changed.
    sector_idx_dir = os.path.join(OUTPUT_DIR, "sector_idx")
    secidx, idx_closes = build_secidx(sector_idx_dir, cfg.SECTOR_INDEX, "security_id", names)
    sector_index_names = {name: (cfg.SECTOR_INDEX[name]["index"] if name in cfg.SECTOR_INDEX else None) for name in names}

    # Global sector benchmarks (config.GLOBAL_SECTOR_INDEX, fetched by run_screener.py /
    # fetch_global_sector_etfs.py via Yahoo Finance into outputs/global_sector_idx/<ticker>.pkl) --
    # same rebased-to-100 shape as the domestic secidx above, just sourced from iShares global sector
    # ETFs instead of NSE indices, since Dhan has no non-Indian instruments. Feeds the "Global
    # Relative Strength" tab and the "Global RS vs Sector" columns/comparison charts, parallel to the
    # domestic ones throughout.
    global_idx_dir = os.path.join(OUTPUT_DIR, "global_sector_idx")
    global_secidx, global_idx_closes = build_secidx(global_idx_dir, cfg.GLOBAL_SECTOR_INDEX, "ticker", names)
    global_sector_index_names = {name: (cfg.GLOBAL_SECTOR_INDEX[name]["index"] if name in cfg.GLOBAL_SECTOR_INDEX else None) for name in names}

    mseries = {}
    for sym in sorted(mneed):
        ind = inds[sym].iloc[-160:]
        mseries[sym] = {"d": [epoch_day(d) for d in ind.index], "c": [round(float(v), 2) for v in ind.close],
                        "e": [round(float(v), 2) for v in ind.ema20], "w": [round(float(v), 2) for v in ind.ema20_w], "r": [round(float(v), 1) for v in ind.rsi_d]}

    wrsseries = {}
    for sym in sorted(wrsneed):
        wind = weeklyrsisma.indicators(daily[sym]).iloc[-130:]      # weekly bars -- 130 matches POS-HM's weekly chart window
        wrsseries[sym] = {"d": [epoch_day(d) for d in wind.index], "c": [round(float(v), 2) for v in wind.close],
                          "s": [None if pd.isna(v) else round(float(v), 2) for v in wind.sma_w],
                          "r": [None if pd.isna(v) else round(float(v), 1) for v in wind.rsi_w]}

    def parse_list(s):   # pros/cons round-tripped through CSV as Python list repr, e.g. "['a', 'b']"
        try:
            return ast.literal_eval(s) if isinstance(s, str) else []
        except (ValueError, SyntaxError):
            return []

    fund = {}
    if fund_scans:
        for r in fund_scans[-1]["df"].itertuples(index=False):
            fund[r.symbol] = {"score": r.score, "pc": r.pros_cons, "gr": r.growth, "pr": r.profitability,
                              "va": r.valuation, "ow": r.ownership, "pe": r.pe, "fpe": r.forward_pe_proxy,
                              "roe": r.roe, "sg": r.sales_growth_3y, "pg": r.profit_growth_3y,
                              "pp": r.promoter_pct, "pchg": r.promoter_change_1y, "pledge": r.pledge_pct,
                              "pros": parse_list(r.pros), "cons": parse_list(r.cons)}
        # Sector P/E: no reliable external source (Screener's peer-comparison table is JS-loaded,
        # not in the static page; NSE's sector-index API returned 404s and its site is aggressive
        # about bot detection, not worth risking the NSE archive calls this project already relies
        # on). So this averages P/E across whatever OTHER stocks we happened to fetch fundamentals
        # for today in the same NSE industry group -- usually a handful of names, not a true
        # industry-wide figure. Sample size is carried alongside it so the portal can say so.
        by_sector = {}
        for sym, f in fund.items():
            if pd.notna(f["pe"]) and sym in sector_of:      # pe can be NaN (not None) straight out of the CSV
                by_sector.setdefault(sector_of[sym], []).append(sym)
        for sym, f in fund.items():
            peers = [s for s in by_sector.get(sector_of.get(sym), []) if s != sym]
            f["spe"] = round(sum(fund[s]["pe"] for s in peers) / len(peers), 1) if peers else None
            f["spen"] = len(peers)

    ws_weeks, ws_series = weekly_sweep_block(daily, cap_of)
    if ws_weeks:
        log.info("weekly liquidity sweep: %d weeks, latest week of %s -> %d of %d stocks",
                 len(ws_weeks), ws_weeks[-1]['week'], len(ws_weeks[-1]['rows']), ws_weeks[-1]['n_scanned'])

    rts = rsi_trade_block()
    rtsseries = rts_series_block(daily, {row[0] for row in rts["trades"]}) if rts else {}

    data = {"longOnly": CIP_LONG_ONLY, "scans": out_scans, "series": series, "mseries": mseries,
            "wrsseries": wrsseries,
            "rts": rts, "rtsseries": rtsseries,
            "secidx": secidx, "sectorIndexNames": sector_index_names,
            "relStrength": rel_strength_block(daily, sector_of, idx_closes, cap_of, fund), "fund": fund,
            "globalSecIdx": global_secidx, "globalSectorIndexNames": global_sector_index_names,
            "globalRelStrength": rel_strength_block(daily, sector_of, global_idx_closes, cap_of, fund,
                                                     cfg.GLOBAL_SECTOR_INDEX, "ticker"),
            "wrsWeekly": weekly_consistency_rows(wrs_by_day, fund_by_day),
            "wsweep": ws_weeks, "wsweepSeries": ws_series,
            "phdWeekly": (phd_weekly := poshmdaily_weekly_rows(poshmdaily_by_day, fund_by_day)),
            "phdMonthly": (phd_monthly := poshmdaily_monthly_rows(phd_weekly)),
            "phdYearly": poshmdaily_yearly_rows(phd_monthly),
            "apWeekly": agfs_poshm_weekly_rows(mom_by_day, poshm_by_day, fund_by_day),
            "inst": shareholding_block(set(daily)),
            "flows": flows_block(), "deals": deals_block(set(daily)),
            "lastPrice": {s: round(v, 2) for s, v in last_close.items()},   # today's real price, symbol -> float;
                                                                            # NOT per scan date -- always "as of now"
            "capOf": {s: c for s, c in cap_of.items() if s in daily},      # symbol -> "large"/"mid"/"small"
            "sectors": {"names": names, "of": {s: sec_idx[n] for s, n in sector_of.items() if s in daily}},
            "bt": {tf: backtest_block(tf) for tf in ("daily", "weekly")},
            "btm": mom_backtest_block(),
            "bt2": {"poshm": simple_backtest_block("poshm", [4, 8, 13]),
                    "poshmdaily": simple_backtest_block("poshmdaily", [5, 10, 20]),
                    "weeklyrsisma": simple_backtest_block("weeklyrsisma", [4, 8, 13])},
            "trk": tracking_block(scans),
            # every screener's current rule parameters, read straight from config.py -- shown as the
            # baseline in the portal's Settings tab. Editing them there does NOT change anything by
            # itself (the portal has no way to reach this machine); it only saves to the artifact's
            # own shared data store, which a Claude Code session reads and applies to config.py by
            # hand, then re-runs the pipeline. See config.py's own docstring.
            "config": {"CIP": cfg.CIP, "GFS_AGFS": cfg.GFS_AGFS, "POSHM": cfg.POSHM, "POSHM_DAILY": cfg.POSHM_DAILY,
                       "WEEKLY_RSI_SMA": cfg.WEEKLY_RSI_SMA, "MARKET_CAP": cfg.MARKET_CAP}}
    # The data goes in sibling portal_data_<n>.js files rather than inline: the artifact host caps the page
    # (and each supporting file) at 16 MB, and the inline page crossed that in Oct 2026. Keys are packed
    # greedily into files of at most CHUNK_BYTES; publish them alongside portal.html (same folder).
    CHUNK_BYTES = 8_000_000
    parts = sorted(((k, json.dumps(v, separators=(",", ":"))) for k, v in data.items()), key=lambda kv: -len(kv[1]))
    chunks = []
    for k, s in parts:
        target = next((c for c in chunks if c["size"] + len(s) <= CHUNK_BYTES), None)
        if target is None:
            target = {"size": 0, "items": []}
            chunks.append(target)
        target["items"].append((k, s))
        target["size"] += len(s)
    for old in glob.glob(os.path.join(HERE, "portal_data_*.js")):
        os.remove(old)
    names = []
    for n, c in enumerate(chunks, 1):
        name = f"portal_data_{n}.js"
        body = ",".join(f"{json.dumps(k)}:{s}" for k, s in c["items"])
        open(os.path.join(HERE, name), "w").write(f"Object.assign(window.__PD=window.__PD||{{}},{{{body}}});\n")
        names.append(name)
    tags = "".join(f'<script src="{name}"></script>\n' for name in names)
    tpl = open(os.path.join(HERE, "portal_template.html")).read()
    html = tpl.replace("<script>\nconst D = /*__DATA__*/null;", tags + "<script>\nconst D = window.__PD;", 1)
    out = os.path.join(HERE, "portal.html")
    open(out, "w").write(html)
    total = len(html) + sum(c["size"] for c in chunks)
    log.info("Wrote %s + %d data files (%.1f MB total, largest %.1f MB, %d scans, %d price series)",
             out, len(names), total / 1e6, max(c['size'] for c in chunks) / 1e6, len(out_scans), len(series))


if __name__ == "__main__":
    main()
