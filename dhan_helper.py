"""
dhan_helper.py
------------------------------------------------------------------
Thin wrapper around Dhan's REST API (v2) for:
  - loading a cached daily access token (see generate_token.py)
  - pulling the current Nifty 500 constituent list from NSE's archive
  - mapping tradingsymbol -> Dhan securityId via their public scrip master
  - fetching daily historical OHLCV and resampling to weekly/monthly

Uses plain `requests` against the documented REST endpoints rather than
the dhanhq-py SDK, since the SDK's constructor/method signatures have
changed across versions -- this way there's nothing version-specific to
get out of sync.

Requires: pip install pandas requests
NOTE: Historical data needs Dhan's "Data APIs" subscription (separate
from the free Trading APIs) -- check current pricing/status on
web.dhan.co under your profile ("dataPlan" field on /v2/profile).
------------------------------------------------------------------
"""

import os
import json
import socket
import time
import datetime as dt
from io import StringIO

import pandas as pd
import requests

from config import MARKET_CAP
import plog

log = plog.get("dhan")

CLIENT_ID = os.environ.get("DHAN_CLIENT_ID", "")
TOKEN_FILE = os.path.join(os.path.dirname(__file__), "access_token.json")

SCRIP_MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
NIFTY500_URL = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
HISTORICAL_URL = "https://api.dhan.co/v2/charts/historical"

# Market-cap classification thresholds, in Rs crore (2026-09 definition): large > 20,000,
# mid 5,000-20,000, small < 5,000. Sourced from Screener.in (see fundamentals.fetch_market_cap) --
# there's no market-cap figure in Dhan's own data (checked directly against their scrip master
# CSV: only instrument/exchange metadata, nothing fundamental). Previously a rank proxy by NSE
# index membership (Nifty 100/Midcap150/Smallcap250); rupee thresholds are more literal but cost
# a much longer daily fetch (~500 Screener.in pages) instead of 3 NSE index-list downloads.
LARGE_CAP_MIN_CR = MARKET_CAP["large_cap_min_cr"]
MID_CAP_MIN_CR = MARKET_CAP["mid_cap_min_cr"]


def wait_for_network(timeout_seconds: int = 300, interval_seconds: int = 10,
                      host: str = "1.1.1.1", port: int = 443) -> None:
    """
    Blocks until outbound connectivity is confirmed, or timeout_seconds
    elapses (then gives up and lets the caller's own request fail naturally).

    Connects by IP rather than hostname, so a resolver that's still settling
    right after an unattended overnight wake -- the case that caused the
    ~90 min cron stall on 2026-09-22 -- can't itself hang the check past its
    per-attempt timeout the way it hung requests.post()'s own timeout that day.
    """
    deadline = time.time() + timeout_seconds
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        try:
            with socket.create_connection((host, port), timeout=5):
                log.info("network check ok (%s:%s, attempt %d)", host, port, attempt)
                return
        except OSError as e:
            log.warning("network check failed (attempt %d): %s -- retrying in %ss", attempt, e, interval_seconds)
            time.sleep(interval_seconds)
    log.error("network still not confirmed after %ss; proceeding anyway", timeout_seconds)


def get_access_token() -> str:
    """Reads the token cached by generate_token.py, checking it hasn't expired."""
    if not os.path.exists(TOKEN_FILE):
        raise RuntimeError(
            "No access_token.json found. Run generate_token.py first "
            "(Dhan access tokens are valid ~24 hours)."
        )
    with open(TOKEN_FILE) as f:
        cached = json.load(f)
    expiry = dt.datetime.fromisoformat(cached["expiryTime"])
    if dt.datetime.now() >= expiry:
        log.error("Dhan access token expired at %s -- every fetch will fail until generate_token.py runs", expiry)
        raise RuntimeError(
            f"Cached Dhan token expired at {expiry}. Run generate_token.py again."
        )
    # the token itself is never logged, only when it expires
    log.info("Dhan access token loaded from %s, valid until %s (%.1fh left)",
             os.path.basename(TOKEN_FILE), expiry, (expiry - dt.datetime.now()).total_seconds() / 3600)
    return cached["accessToken"]


def get_nifty500_symbols() -> list:
    """Pull the current Nifty 500 constituent list from NSE's public archive."""
    t = time.monotonic()
    try:
        resp = requests.get(NIFTY500_URL, timeout=15,
                             headers={"User-Agent": "Mozilla/5.0"})
    except requests.RequestException as e:
        log.error("NSE Nifty 500 list: request failed after %.2fs: %s", time.monotonic() - t, e)
        raise
    log.info("NSE Nifty 500 list: HTTP %s in %.2fs (%d bytes)",
             resp.status_code, time.monotonic() - t, len(resp.content))
    if resp.status_code != 200:
        log.error("NSE Nifty 500 list: HTTP %s: %s", resp.status_code, resp.text[:200])
    resp.raise_for_status()
    df = pd.read_csv(StringIO(resp.text))
    symbols = df["Symbol"].str.strip().tolist()
    log.info("NSE Nifty 500 list: %d symbols", len(symbols))
    if len(symbols) < 400:
        log.warning("NSE Nifty 500 list has only %d symbols (expected ~500) -- check the constituent file",
                    len(symbols))
    return symbols


def get_sectors(cache_path: str = None) -> dict:
    """
    symbol -> sector (NSE's 'Industry' grouping from the Nifty 500 constituent file).
    Refreshed from NSE when reachable; otherwise the last saved copy (outputs/sectors.csv) is used.
    """
    cache_path = cache_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs", "sectors.csv")
    try:
        resp = requests.get(NIFTY500_URL, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        df = pd.read_csv(StringIO(resp.text))
        out = pd.DataFrame({"symbol": df["Symbol"].str.strip(), "sector": df["Industry"].str.strip()})
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        out.to_csv(cache_path, index=False)
    except Exception as e:
        if not os.path.exists(cache_path):
            raise
        log.warning("NSE sector list unavailable (%s) -- using saved copy %s", e, cache_path)
        out = pd.read_csv(cache_path)
    return dict(zip(out["symbol"], out["sector"]))


def classify_cap(market_cap_cr) -> str:
    """Rs crore -> "large" (>20,000) / "mid" (5,000-20,000) / "small" (<5,000), or None if the
    figure itself is None (page unreadable, or no Market Cap line on it)."""
    if market_cap_cr is None:
        return None
    if market_cap_cr > LARGE_CAP_MIN_CR:
        return "large"
    if market_cap_cr >= MID_CAP_MIN_CR:
        return "mid"
    return "small"


def get_market_caps(symbols: list, cache_path: str = None) -> dict:
    """
    symbol -> "large" | "mid" | "small", by actual market cap in Rs crore (see classify_cap).
    A symbol whose Screener.in page couldn't be read, or has no Market Cap figure, is simply
    absent from the returned dict.

    This scrapes every symbol in `symbols` (~500 for the full Nifty 500, ~20-25 minutes at
    fundamentals.REQUEST_DELAY apart -- a public page, not an API meant for bulk/scheduled use,
    same politeness constraint fundamentals.py already documents) and refreshes
    outputs/market_caps.csv; falls back to that saved copy if the run comes back empty (e.g.
    Screener.in unreachable) rather than wiping out cap data for the whole run over a transient
    failure. Individual symbol failures are tolerated silently and simply don't appear in the map.
    """
    import fundamentals   # imported here, not at module load, to avoid a needless import for
                           # every dhan_helper caller that never touches market caps
    cache_path = cache_path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                             "outputs", "market_caps.csv")
    out, holdings = {}, {}
    try:
        if not symbols:
            raise ValueError("no symbols given")
        log.info("market-cap pass: %d symbols from Screener.in", len(symbols))
        t0 = time.monotonic()
        n_missing = n_failed = 0
        for i, sym in enumerate(symbols):
            if i:
                time.sleep(fundamentals.REQUEST_DELAY)
            try:
                mcap, hold = fundamentals.fetch_market_cap_and_holding(sym)
                cap = classify_cap(mcap)
            except Exception as e:
                n_failed += 1
                log.error("market cap [%d/%d] %s: failed: %s", i + 1, len(symbols), sym, e)
                continue
            if cap:
                out[sym] = cap
                log.info("market cap [%d/%d] %s: Rs %s cr -> %s", i + 1, len(symbols), sym, f"{mcap:,.0f}", cap)
            else:
                n_missing += 1
                log.warning("market cap [%d/%d] %s: no Market Cap figure on page", i + 1, len(symbols), sym)
            if hold.get("quarters"):
                holdings[sym] = hold
        log.info("market-cap pass done in %.1fs: %d classified, %d no figure, %d failed",
                 time.monotonic() - t0, len(out), n_missing, n_failed)
        if not out:
            raise ValueError("no symbol classified this run -- treating as failed, keeping the old cache")
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        pd.DataFrame({"symbol": list(out.keys()), "cap": list(out.values())}).to_csv(cache_path, index=False)
        # FII/DII/promoter quarterly history from the same pages, for the portal's FII / DII tab.
        # Only rewritten when this run actually read some -- otherwise the previous file stays.
        if holdings:
            pd.DataFrame([{"symbol": s, **{k: json.dumps(v) for k, v in h.items()}} for s, h in holdings.items()]
                         ).to_csv(os.path.join(os.path.dirname(cache_path), "shareholding.csv"), index=False)
    except Exception as e:
        if not os.path.exists(cache_path):
            raise
        log.error("market-cap pass failed (%s) -- using saved copy %s", e, cache_path)
        cached = pd.read_csv(cache_path)
        out = dict(zip(cached["symbol"], cached["cap"]))
    return out


def _find_col(df, *candidates):
    for c in df.columns:
        cu = c.strip().upper()
        if any(cand in cu for cand in candidates):
            return c
    return None


def build_security_id_map(exchange: str = "NSE", segment_prefix: str = "E") -> dict:
    """
    tradingsymbol -> Dhan securityId, for NSE equities, from Dhan's public
    scrip master CSV. Column names are matched by substring rather than
    hardcoded exactly, since Dhan's CSV schema does shift between
    releases -- if this raises, print(df.columns) and adjust the
    candidate substrings below to match what's actually in the file.
    """
    t = time.monotonic()
    try:
        resp = requests.get(SCRIP_MASTER_URL, timeout=30)
    except requests.RequestException as e:
        log.error("Dhan scrip master: request failed after %.2fs: %s", time.monotonic() - t, e)
        raise
    log.info("Dhan scrip master: HTTP %s in %.2fs (%d bytes)",
             resp.status_code, time.monotonic() - t, len(resp.content))
    if resp.status_code != 200:
        log.error("Dhan scrip master: HTTP %s: %s", resp.status_code, resp.text[:200])
    resp.raise_for_status()
    df = pd.read_csv(StringIO(resp.text))

    exch_col = _find_col(df, "EXCH_ID")
    seg_col = _find_col(df, "SEGMENT")
    sec_id_col = _find_col(df, "SECURITY_ID")
    symbol_col = (_find_col(df, "TRADING_SYMBOL") or
                  _find_col(df, "SYMBOL_NAME") or
                  _find_col(df, "CUSTOM_SYMBOL"))

    if not all([exch_col, seg_col, sec_id_col, symbol_col]):
        raise RuntimeError(
            "Couldn't confidently identify exchange/segment/security-id/symbol "
            f"columns in Dhan's scrip master CSV. Columns present: {list(df.columns)}. "
            "Update the candidate substrings in build_security_id_map()."
        )

    mask = (df[exch_col].astype(str).str.upper() == exchange) & \
           (df[seg_col].astype(str).str.upper().str.startswith(segment_prefix.upper()))
    filtered = df[mask]
    mapping = dict(zip(filtered[symbol_col].astype(str).str.strip(), filtered[sec_id_col]))
    log.info("Dhan scrip master: %d NSE equity security_ids mapped (of %d rows)", len(mapping), len(df))
    return mapping


NIFTY50_SECURITY_ID = "13"   # Dhan's scrip master: SEM_TRADING_SYMBOL "NIFTY" / SEM_CUSTOM_SYMBOL "Nifty 50", segment I (index)


def fetch_history(access_token: str, security_id, days_back: int = 800,
                   exchange_segment: str = "NSE_EQ", instrument: str = "EQUITY",
                   label: str = None) -> pd.DataFrame:
    """
    Dhan doesn't provide native weekly/monthly candles -- fetch daily and
    resample() below to build the other two timeframes.

    exchange_segment/instrument default to NSE equities; pass exchange_segment="IDX_I",
    instrument="INDEX" for an index such as NIFTY50_SECURITY_ID.
    """
    to_date = dt.date.today()
    from_date = to_date - dt.timedelta(days=days_back)
    payload = {
        "securityId": str(security_id),
        "exchangeSegment": exchange_segment,
        "instrument": instrument,
        "expiryCode": 0,
        "oi": False,
        "fromDate": from_date.isoformat(),
        "toDate": to_date.isoformat(),
    }
    headers = {"Content-Type": "application/json", "access-token": access_token}
    who = label or f"secid={security_id}"
    t = time.monotonic()
    try:
        resp = requests.post(HISTORICAL_URL, json=payload, headers=headers, timeout=20)
    except requests.RequestException as e:
        log.error("Dhan historical %s (%s): request failed after %.2fs: %s",
                  who, exchange_segment, time.monotonic() - t, e)
        raise
    elapsed = time.monotonic() - t
    if resp.status_code != 200:
        # error bodies are short JSON messages; cut it so one bad response can't flood the log
        log.error("Dhan historical %s (%s): HTTP %s in %.2fs: %s",
                  who, exchange_segment, resp.status_code, elapsed, resp.text[:200])
        resp.raise_for_status()
    data = resp.json()
    if not data.get("timestamp"):
        log.warning("Dhan historical %s (%s): HTTP 200 in %.2fs but no bars returned",
                    who, exchange_segment, elapsed)
        return pd.DataFrame()

    # Dhan stamps each daily bar at IST midnight (= previous day 18:30 UTC). Shift by
    # +5:30 so the index is the true trading date; otherwise Monday shows as Sunday and
    # weekly/monthly resampling groups bars into the wrong week/month.
    idx = pd.to_datetime(data["timestamp"], unit="s") + pd.Timedelta(hours=5, minutes=30)
    df = pd.DataFrame({
        "open": data["open"], "high": data["high"], "low": data["low"],
        "close": data["close"], "volume": data["volume"],
    }, index=idx)
    df.index.name = "date"

    # sanity checks on what came back -- the point of these logs is to show whether the fetch was good
    last = df.index[-1].date()
    n_nan = int(df["close"].isna().sum())
    n_zero = int((df["close"] <= 0).sum())
    stale_days = (dt.date.today() - last).days
    msg = "Dhan historical %s (%s): HTTP 200 in %.2fs, %d bars %s..%s, last close %s"
    args = [who, exchange_segment, elapsed, len(df), df.index[0].date(), last, df["close"].iloc[-1]]
    if n_nan or n_zero or stale_days > 4:
        log.warning(msg + " | CHECK: %d NaN close, %d non-positive close, last bar %d days old",
                    *args, n_nan, n_zero, stale_days)
    else:
        log.info(msg, *args)
    return df


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """rule: 'W' for weekly, 'ME' for monthly."""
    if df.empty:
        return df
    agg = {"open": "first", "high": "max", "low": "min",
           "close": "last", "volume": "sum"}
    return df.resample(rule).agg(agg).dropna()


def throttle(call_index: int, every: int = 3, seconds: float = 1.0):
    """
    Dhan's Data APIs are rate-limited; exact current limits are on their
    Annexure/rate-limit docs page -- worth checking and tuning this if
    you see HTTP 429s. This default is deliberately conservative.
    """
    if call_index % every == 0:
        time.sleep(seconds)
