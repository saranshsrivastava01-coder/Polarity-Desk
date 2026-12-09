"""
fetch_global_sector_etfs.py
------------------------------------------------------------------
Standalone fetch of every GLOBAL sector benchmark ETF in config.py's
GLOBAL_SECTOR_INDEX mapping, into outputs/global_sector_idx/<ticker>.pkl --
the same fetch run_screener.py now also does as part of its normal daily
run (see its own global-sector-ETF block, right after the domestic
sector-index fetch). This script exists so the cache can be populated (or
refreshed) on demand, without waiting for -- or re-running -- the full
~35-minute screener pipeline, same reasoning as fetch_sector_indices.py
being its own script rather than folded into run_screener.py.

Unlike every other price fetch in this project, this one does NOT go
through Dhan -- Dhan is an Indian brokerage and has no non-Indian
instruments. These are iShares global sector ETFs (NYSE Arca), fetched via
Yahoo Finance (yfinance) instead. Each pickle is normalized to the exact
same shape dhan_helper.fetch_history() returns (lowercase open/high/low/
close/volume columns, tz-naive DatetimeIndex named "date") so build_portal.py
can treat these caches identically to the Dhan-sourced ones.

Usage: python fetch_global_sector_etfs.py
------------------------------------------------------------------
"""

import os
import time
import pandas as pd
import yfinance as yf

from dhan_helper import wait_for_network
from config import GLOBAL_SECTOR_INDEX
from run_screener import OUTPUT_DIR
import plog

log = plog.get("global_etfs")


def fetch_ticker_history(ticker: str, days_back: int = 2500) -> pd.DataFrame:
    raw = yf.Ticker(ticker).history(period=f"{days_back}d", auto_adjust=False)
    if raw.empty:
        return pd.DataFrame()
    idx = raw.index.tz_localize(None)  # yfinance returns tz-aware (exchange-local) timestamps
    df = pd.DataFrame({
        "open": raw["Open"].values, "high": raw["High"].values, "low": raw["Low"].values,
        "close": raw["Close"].values, "volume": raw["Volume"].values,
    }, index=idx)
    df.index.name = "date"
    return df


def main():
    wait_for_network(timeout_seconds=60)
    global_idx_dir = os.path.join(OUTPUT_DIR, "global_sector_idx")
    os.makedirs(global_idx_dir, exist_ok=True)
    tickers = sorted({v["ticker"] for v in GLOBAL_SECTOR_INDEX.values()})
    names_by_ticker = {}
    for name, v in GLOBAL_SECTOR_INDEX.items():
        names_by_ticker.setdefault(v["ticker"], []).append(name)
    log.info("Fetching %d distinct global sector ETFs (%d sector mappings)",
             len(tickers), sum(len(v) for v in names_by_ticker.values()))
    ok = 0
    for i, ticker in enumerate(tickers):
        if i:
            time.sleep(1.5)  # be polite to Yahoo's unofficial endpoint -- no documented rate limit,
        try:                 # but this project's own Dhan fetches throttle similarly
            t = time.monotonic()
            df = fetch_ticker_history(ticker)
            if df.empty:
                log.warning("[%d/%d] global ETF %s: Yahoo returned no data -- used by %s", i + 1, len(tickers),
                            ticker, ", ".join(names_by_ticker[ticker]))
                continue
            pd.to_pickle(df, os.path.join(global_idx_dir, f"{ticker}.pkl"))
            ok += 1
            log.info("[%d/%d] global ETF %s: %d bars, latest %s in %.2fs -- used by %s", i + 1, len(tickers),
                     ticker, len(df), df.index[-1].date(), time.monotonic() - t,
                     ", ".join(names_by_ticker[ticker]))
        except Exception as e:
            log.error("[%d/%d] global ETF %s: failed (%s) -- used by %s", i + 1, len(tickers), ticker, e,
                      ", ".join(names_by_ticker[ticker]))
    log.info("global ETFs done: %d/%d fetched", ok, len(tickers))


if __name__ == "__main__":
    main()
