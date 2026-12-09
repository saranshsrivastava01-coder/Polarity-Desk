"""
run_screener.py
------------------------------------------------------------------
Daily screener across the Nifty 500 universe, using Dhan for data:
  * CIP    -- S/R role-reversal, on daily, weekly and monthly timeframes
  * GFS/AGFS -- RSI/EMA momentum (momentum.py)
  * POS-HM -- positional-trading momentum on weekly bars (poshm.py);
              folded in here rather than scheduled separately, so it
              only meaningfully changes when a new weekly candle closes
  * POS-HM Daily -- the same three-indicator shape as POS-HM, but on daily bars with a looser
                     RSI threshold (poshmdaily.py); build_portal.py rolls this up into weekly
                     and monthly consistency lists, same idea as Weekly RSI-SMA's weekly list
  * Weekly RSI-SMA -- weekly RSI(14)>60 & close>weekly SMA(10) (weeklyrsisma.py); a separate
                       weekly rollup (build_portal.py) tracks which stocks matched every
                       trading day scanned so far each week -- the "final weekly list"
Also logs each day's close against every open signal for all five
(tracker.py), so performance since the signal can be seen day by day.

Intended to run on a schedule (cron / Task Scheduler) around 5 PM IST,
after the EOD candle settles.

Output: outputs/sr_flips_<YYYYMMDD_HHMM>.csv, ranked by score, newest
flips (within RECENT_FLIP_WINDOW bars) only.

Logging: every ticker gets one line with its fetch status, bar count and
which strategies matched (outputs/logs/run_screener_<run_id>.log, and
stdout). Per-stage timings and an end-of-scan summary are logged too.
Per-symbol fetch failures are logged as "SYMBOL FAILED", which cron_runner.py counts.
------------------------------------------------------------------
"""

import os
import time
import datetime as dt
from contextlib import contextmanager

import pandas as pd

import plog
import momentum
import poshm
import poshmdaily
import weeklyrsisma
import tracker
import history
import fundamentals
import flows

from sr_flip import atr, find_swing_points, cluster_zones, detect_flips, score_flip
from dhan_helper import (get_access_token, get_nifty500_symbols,
                          build_security_id_map, fetch_history, resample, throttle,
                          wait_for_network, get_market_caps, NIFTY50_SECURITY_ID)
from config import CIP, SECTOR_INDEX, GLOBAL_SECTOR_INDEX

log = plog.get("screener")

RECENT_FLIP_WINDOW = CIP["recent_flip_window"]   # only report flips whose retest confirmed within the last N bars
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "outputs")
TIMEFRAME_WEIGHTS = {"daily": CIP["tf_weight_daily"], "weekly": CIP["tf_weight_weekly"], "monthly": CIP["tf_weight_monthly"]}


@contextmanager
def stage(name: str):
    """Logs START and DONE (with elapsed seconds) around one stage of the run."""
    log.info("STAGE start: %s", name)
    t = time.monotonic()
    try:
        yield
    finally:
        log.info("STAGE done: %s (%.1fs)", name, time.monotonic() - t)


def flips_for(tf_df: pd.DataFrame) -> list:
    """Run the full pipeline on one symbol/timeframe dataframe."""
    if tf_df.empty or len(tf_df) < 60:
        return []
    atr_s = atr(tf_df)
    highs, lows = find_swing_points(tf_df)   # left/right come from config.py's defaults on sr_flip.find_swing_points
    zones = cluster_zones(tf_df, highs, lows, atr_s)
    flips = detect_flips(tf_df, zones, atr_s)
    n = len(tf_df)
    return [f for f in flips if (n - 1 - f["retest_idx"]) <= RECENT_FLIP_WINDOW]


def scan_rows(symbol: str, daily_df: pd.DataFrame) -> list:
    """All current flip signals for one symbol across the three timeframes."""
    rows = []
    for tf_name, tf_df in [("daily", daily_df),
                           ("weekly", resample(daily_df, "W")),
                           ("monthly", resample(daily_df, "ME"))]:
        for f in flips_for(tf_df):
            rows.append({
                "symbol": symbol,
                "timeframe": tf_name,
                "level": round(f["zone_level"], 2),
                "flip": f"{f['original_role']} -> {f['new_role']}",
                "score": score_flip(f, len(tf_df), TIMEFRAME_WEIGHTS[tf_name]),
                "touches": f["touch_count"],
                "vol_confirmed": f["breakout_vol_confirmed"],
                "breakout_date": tf_df.index[f["breakout_idx"]].date().isoformat(),
                "retest_date": tf_df.index[f["retest_idx"]].date().isoformat(),
            })
    return rows


def main():
    run_t0 = time.monotonic()
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with stage("network + Dhan token"):
        wait_for_network(timeout_seconds=60)  # short: generate_token.py already confirmed connectivity moments ago
        access_token = get_access_token()
    with stage("symbol universe"):
        symbols = get_nifty500_symbols()
        sec_id_map = build_security_id_map()
    with stage("market caps (Screener.in, all symbols)"):
        market_caps = get_market_caps(symbols)   # full-universe Screener.in scrape, ~20-25 minutes -- see dhan_helper.get_market_caps
    with stage("FII/DII flows + bulk/block deals"):
        try:   # FII/DII daily flows + bulk/block deals for the portal's FII / DII tab -- see flows.py; never blocks the scan
            log.info("Flows: %s", flows.update_all())
        except Exception as e:
            log.error("flows update failed (%s); FII / DII tab keeps its previous flow and deal data", e)
    with stage("Nifty 50 benchmark"):
        try:
            nifty_df = fetch_history(access_token, NIFTY50_SECURITY_ID, days_back=2500,
                                      exchange_segment="IDX_I", instrument="INDEX", label="Nifty 50")
            nifty_close = nifty_df["close"]
            # kept separate from outputs/cache/ (per-symbol only), so it doesn't contaminate the Nifty 500
            # symbol caches build_portal.py iterates elsewhere. No screener needs it since Super Momentum was
            # removed (2026-11-17); still saved as a market benchmark for back-tests and ad-hoc checks.
            pd.to_pickle(nifty_df, os.path.join(OUTPUT_DIR, "nifty50.pkl"))
            log.info("Nifty 50 benchmark saved (%d bars)", len(nifty_df))
        except Exception as e:
            # Never take the whole run down over the benchmark -- no screener depends on it.
            log.error("couldn't fetch the Nifty 50 benchmark (%s); nifty50.pkl keeps its previous copy", e)
            nifty_close = None

    # Real NSE sector indices (config.SECTOR_INDEX) -- one fetch per DISTINCT security_id, since
    # several portal sectors share the same benchmark (e.g. the Nifty 500 fallback used by sectors
    # with no dedicated index). Cached separately from nifty50.pkl/outputs/cache/ for the same reason
    # those are: build_portal.py can reload these offline without touching the per-symbol caches.
    with stage("NSE sector indices"):
        sector_idx_dir = os.path.join(OUTPUT_DIR, "sector_idx")
        os.makedirs(sector_idx_dir, exist_ok=True)
        sector_ids = sorted({v["security_id"] for v in SECTOR_INDEX.values()})
        ok_sec = []
        for i, security_id in enumerate(sector_ids):
            # every call, same as fetch_sector_indices.py -- the 08:38 and 17:29 runs both hit Dhan's
            # DH-904 rate limit on these ~9 back-to-back calls at run_screener's default 1-in-3 cadence
            throttle(i, every=1, seconds=1.5)
            try:
                idx_df = fetch_history(access_token, security_id, days_back=2500,
                                        exchange_segment="IDX_I", instrument="INDEX",
                                        label=f"sector index {security_id}")
                pd.to_pickle(idx_df, os.path.join(sector_idx_dir, f"{security_id}.pkl"))
                ok_sec.append(security_id)
            except Exception as e:
                log.error("sector index %s: couldn't fetch (%s); sectors benchmarked to it fall back to "
                          "their last cached value, if any", security_id, e)
        log.info("sector indices: %d/%d fetched", len(ok_sec), len(sector_ids))

    # Global sector benchmarks (config.GLOBAL_SECTOR_INDEX) -- iShares global sector ETFs, one fetch
    # per distinct ticker. Dhan has no non-Indian instruments, so this goes through Yahoo Finance
    # (yfinance) instead -- see fetch_global_sector_etfs.py for the standalone/on-demand version and
    # why the returned frame is normalized to dhan_helper's own open/high/low/close/volume shape.
    # Wrapped separately from the domestic fetch above so a Yahoo hiccup can't take that one down too.
    with stage("global sector ETFs (Yahoo)"):
        try:
            from fetch_global_sector_etfs import fetch_ticker_history
            global_idx_dir = os.path.join(OUTPUT_DIR, "global_sector_idx")
            os.makedirs(global_idx_dir, exist_ok=True)
            tickers = sorted({v["ticker"] for v in GLOBAL_SECTOR_INDEX.values()})
            ok_etf = []
            for i, ticker in enumerate(tickers):
                if i:
                    time.sleep(1.5)
                try:
                    df = fetch_ticker_history(ticker)
                    if df.empty:
                        log.warning("global ETF %s: Yahoo returned no bars", ticker)
                        continue
                    pd.to_pickle(df, os.path.join(global_idx_dir, f"{ticker}.pkl"))
                    ok_etf.append(ticker)
                    log.info("global ETF %s: %d bars, latest %s", ticker, len(df), df.index[-1].date())
                except Exception as e:
                    log.error("global ETF %s: couldn't fetch (%s); sectors benchmarked to it fall back to "
                              "their last cached value, if any", ticker, e)
            log.info("global ETFs: %d/%d fetched", len(ok_etf), len(tickers))
        except Exception as e:
            log.error("global sector ETF fetch skipped entirely (%s); global relative-strength falls back "
                      "to last cached values, if any", e)

    results, mom_results, poshm_results, poshmdaily_results, weeklyrsisma_results, last_bars = [], [], [], [], [], []
    cip_new, mom_new, poshm_new, poshmdaily_new, weeklyrsisma_new, close_of = [], [], [], [], [], {}
    skipped_no_id, failed, no_bars = [], [], []
    total = len(symbols)
    log.info("STAGE start: per-symbol scan of %d symbols", total)
    scan_t0 = time.monotonic()
    for idx, symbol in enumerate(symbols):
        pos = f"[{idx + 1:>3}/{total}]"
        sym_t0 = time.monotonic()
        security_id = sec_id_map.get(symbol)
        if security_id is None:
            skipped_no_id.append(symbol)
            log.warning("%s %s: no NSE equity security_id in Dhan scrip master -- skipped", pos, symbol)
            continue
        try:
            daily_df = fetch_history(access_token, security_id, days_back=2500, label=symbol)
        except Exception as e:
            failed.append(symbol)
            log.error("%s %s: SYMBOL FAILED, Dhan fetch error: %s", pos, symbol, e)
            throttle(idx)
            continue
        if daily_df.empty:
            no_bars.append(symbol)
            log.warning("%s %s: no bars returned -- skipped", pos, symbol)
            throttle(idx)
            continue

        sym_flips = scan_rows(symbol, daily_df)
        results += sym_flips
        for f in sym_flips:      # tracked signal per flip -- keyed by retest date AND level, since the same
                                 # symbol/timeframe can flip two different price zones on one day. Buy side
                                 # only (resistance -> support once broken) -- matches CIP_LONG_ONLY in the
                                 # portal; a short (support -> resistance) is never tracked. Weekly/monthly
                                 # only -- daily flips are noisier and not tracked.
            if not f["flip"].endswith("support") or f["timeframe"] == "daily":
                continue
            cip_new.append({"signal_id": f"{symbol}|{f['timeframe']}|{f['retest_date']}|{f['level']}",
                             "symbol": symbol, "sign": 1,
                             "timeframe": f["timeframe"], "flip": f["flip"], "score": f["score"],
                             "vol_confirmed": f["vol_confirmed"]})

        sym_mom = momentum.scan_rows(symbol, daily_df)
        mom_results += sym_mom
        if sym_mom:               # only the first day a strategy trips starts a new tracked signal
            ind = momentum.indicators(daily_df)
            fl = momentum.flags(ind)
            for r in sym_mom:
                s = r["strategy"]
                if len(fl) >= 2 and bool(fl[s].iloc[-1]) and not bool(fl[s].iloc[-2]):
                    mom_new.append({"signal_id": f"{symbol}|{s}|{daily_df.index[-1].date().isoformat()}",
                                     "symbol": symbol, "sign": 1, "strategy": s})

        pos_row = poshm.scan_row(symbol, daily_df, market_caps.get(symbol))
        if pos_row:
            poshm_results.append(pos_row)
            # week-scoped id: dedupes re-checks within the same week, so tracking still starts once per week
            week_start = (daily_df.index[-1] - pd.Timedelta(days=daily_df.index[-1].weekday())).date()
            poshm_new.append({"signal_id": f"{symbol}|{week_start.isoformat()}", "symbol": symbol,
                               "sign": 1, "cap": pos_row["cap"]})

        phd_row = poshmdaily.scan_row(symbol, daily_df, market_caps.get(symbol))
        if phd_row:                # daily-basis condition can hold for days, but tracking starts only the day it first fires
            poshmdaily_results.append(phd_row)
            phd_ind = poshmdaily.indicators(daily_df)
            phd_fl = poshmdaily.flags(phd_ind)
            if len(phd_fl) >= 2 and bool(phd_fl.iloc[-1]) and not bool(phd_fl.iloc[-2]):
                poshmdaily_new.append({"signal_id": f"{symbol}|{daily_df.index[-1].date().isoformat()}",
                                        "symbol": symbol, "sign": 1, "cap": phd_row["cap"]})

        wrs_row = weeklyrsisma.scan_row(symbol, daily_df, market_caps.get(symbol))
        if wrs_row:
            weeklyrsisma_results.append(wrs_row)
            # week-scoped id, same as POS-HM: dedupes re-checks within the same week, so tracking
            # still only starts once per week even though the condition can hold for many weeks
            week_start = (daily_df.index[-1] - pd.Timedelta(days=daily_df.index[-1].weekday())).date()
            weeklyrsisma_new.append({"signal_id": f"{symbol}|{week_start.isoformat()}", "symbol": symbol,
                                      "sign": 1, "cap": wrs_row["cap"]})

        # one line per ticker: what it matched, so the log shows every ticker processed and its outcome
        matches = []
        if sym_flips:
            matches.append(f"CIP={len(sym_flips)}")
        matches += [r["strategy"] for r in sym_mom]
        if pos_row:
            matches.append("POSHM")
        if phd_row:
            matches.append("POSHMDAILY")
        if wrs_row:
            matches.append("WEEKLYRSISMA")
        log.info("%s %s: close=%.2f bars=%d last=%s | matches: %s | %.2fs",
                 pos, symbol, float(daily_df["close"].iloc[-1]), len(daily_df),
                 daily_df.index[-1].date(), ", ".join(matches) or "none",
                 time.monotonic() - sym_t0)

        close_of[symbol] = float(daily_df["close"].iloc[-1])
        last_bars.append(daily_df.index[-1].date())
        try:  # keep the price cache fresh for build_portal / backtest / backfill
            os.makedirs(os.path.join(OUTPUT_DIR, "cache"), exist_ok=True)
            pd.to_pickle(daily_df, os.path.join(OUTPUT_DIR, "cache", f"{symbol}.pkl"))
        except Exception as e:
            log.warning("%s %s: couldn't refresh price cache (%s)", pos, symbol, e)

        throttle(idx)  # keep Dhan's Data API rate limit happy

    fetched = total - len(skipped_no_id) - len(failed) - len(no_bars)
    log.info("per-symbol scan done in %.1fs: %d fetched+scanned, %d skipped (no security_id), "
             "%d no bars, %d failed",
             time.monotonic() - scan_t0, fetched, len(skipped_no_id), len(no_bars), len(failed))
    if skipped_no_id:
        log.warning("skipped, no Dhan security_id (%d): %s", len(skipped_no_id), ", ".join(skipped_no_id))
    if no_bars:
        log.warning("skipped, no bars (%d): %s", len(no_bars), ", ".join(no_bars))
    if failed:
        log.error("failed fetches (%d): %s", len(failed), ", ".join(failed))
    log.info("signals found: CIP %d (%d weekly/monthly, %d breakout-support), GFS/AGFS %d, POS-HM %d, "
             "POS-HM Daily %d, Weekly RSI-SMA %d",
             len(results), sum(1 for r in results if r["timeframe"] != "daily"), len(cip_new),
             len(mom_results), len(poshm_results), len(poshmdaily_results), len(weeklyrsisma_results))

    with stage("write scan CSV"):
        out_df = pd.DataFrame(results)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M")
        out_path = os.path.join(OUTPUT_DIR, f"sr_flips_{stamp}.csv")

        if not out_df.empty:
            out_df = out_df.sort_values("score", ascending=False)
        out_df.to_csv(out_path, index=False)
        log.info("Wrote %d flip signals to %s", len(out_df), out_path)

    if last_bars:  # keep this scan in the history (one file per scan, never overwritten)
        asof = max(set(last_bars), key=last_bars.count)   # most common last bar = the scan date
        log.info("scan as-of date (most common last bar): %s", asof)
        now = dt.datetime.now()
        # Runs at 4 AM, before market open -- "fresh" means asof is the *previous* trading day, not
        # today (today's own candle won't exist until after the close). Weekends are skipped; NSE
        # holidays aren't (no calendar source for those here), so this can still under-warn or, the
        # morning right after a holiday, over-warn by one day -- a false positive there is fine, a
        # silent miss the rest of the year isn't. (Previously gated on now.hour>=16, a leftover from
        # when this ran at 5 PM post-close -- that condition never fired at 4 AM and silently hid this.)
        expected = now.date() - dt.timedelta(days=1)
        while expected.weekday() >= 5:
            expected -= dt.timedelta(days=1)
        if asof < expected:
            log.warning("newest price bar is %s, expected at least %s. Dhan may not have published the "
                        "latest candle yet at this run time, or there's an NSE holiday in between. "
                        "This scan repeats %s's data.", asof, expected, asof)
        with stage("history + tracking"):
            log.info("History: %s", history.save_scan(results, asof, 'live'))
            log.info("History: %s  (%d GFS, %d AGFS)",
                     history.save_scan(mom_results, asof, 'live', prefix='mom'),
                     sum(r['strategy'] == 'GFS' for r in mom_results),
                     sum(r['strategy'] == 'AGFS' for r in mom_results))
            log.info("History: %s  (%d large, %d mid, %d small)",
                     history.save_scan(poshm_results, asof, 'live', prefix='poshm'),
                     sum(r['cap'] == 'large' for r in poshm_results),
                     sum(r['cap'] == 'mid' for r in poshm_results),
                     sum(r['cap'] == 'small' for r in poshm_results))
            log.info("History: %s  (%d large, %d mid, %d small)",
                     history.save_scan(poshmdaily_results, asof, 'live', prefix='poshmdaily'),
                     sum(r['cap'] == 'large' for r in poshmdaily_results),
                     sum(r['cap'] == 'mid' for r in poshmdaily_results),
                     sum(r['cap'] == 'small' for r in poshmdaily_results))
            log.info("History: %s  (%d matches)",
                     history.save_scan(weeklyrsisma_results, asof, 'live', prefix='weeklyrsisma'),
                     len(weeklyrsisma_results))

            log.info("Tracking: %s", tracker.update('cip', cip_new, asof, close_of))
            log.info("Tracking: %s", tracker.update('mom', mom_new, asof, close_of))
            log.info("Tracking: %s", tracker.update('poshm', poshm_new, asof, close_of))
            log.info("Tracking: %s", tracker.update('poshmdaily', poshmdaily_new, asof, close_of))
            log.info("Tracking: %s", tracker.update('weeklyrsisma', weeklyrsisma_new, asof, close_of))

        # Fundamentals (Screener.in scrape -- see fundamentals.py): AGFS, POS-HM, POS-HM Daily and
        # Weekly RSI-SMA matches only, kept light and polite
        # towards a public page rather than an API meant for bulk/scheduled use.
        with stage(f"fundamentals (Screener.in, matched symbols)"):
            sources = {}
            for r in mom_results:
                if r["strategy"] == "AGFS":
                    sources.setdefault(r["symbol"], set()).add("AGFS")
            for r in poshm_results:
                sources.setdefault(r["symbol"], set()).add("POSHM")
            for r in poshmdaily_results:
                sources.setdefault(r["symbol"], set()).add("POSHMDAILY")
            for r in weeklyrsisma_results:
                sources.setdefault(r["symbol"], set()).add("WEEKLYRSISMA")
            log.info("fundamentals: %d matched symbols to score", len(sources))
            fund_results = []
            for i, (sym, srcs) in enumerate(sources.items()):
                if i:
                    time.sleep(fundamentals.REQUEST_DELAY)
                try:
                    f = fundamentals.fetch_scored(sym)
                except Exception as e:
                    log.error("fundamentals %s: failed: %s", sym, e)
                    continue
                if f:
                    fund_results.append({**f, "source": "+".join(sorted(srcs))})
                    log.info("fundamentals [%d/%d] %s: score %s (%s)", i + 1, len(sources), sym,
                             f["score"], "+".join(sorted(srcs)))
                else:
                    log.warning("fundamentals [%d/%d] %s: no usable data (page missing or nothing to score)",
                                i + 1, len(sources), sym)
            log.info("History: %s  (%d/%d scored)",
                     history.save_scan(fund_results, asof, 'live', prefix='fund'),
                     len(fund_results), len(sources))

    with stage("charts + summary report"):
        try:  # charts + top-N summary for quick review
            import report
            report.main(10)
        except Exception as e:
            log.error("report step failed (CSV is unaffected): %s", e)

    log.info("Screener finished in %.1fs", time.monotonic() - run_t0)


if __name__ == "__main__":
    main()
