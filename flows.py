"""
flows.py
------------------------------------------------------------------
Daily institutional-flow data for the portal's FII / DII tab -- the higher-frequency complement
to the quarterly shareholding pattern (fundamentals._parse_holding_history), which is the only
stock-level FII/DII holding source and is filed just once a quarter.

Three public sources, all plain report pages / files (no login, no API):
  1. NSDL "Daily Trends in FPI Investments", current month -- every reporting day of the month
     so far, so a missed run loses nothing until the month rolls over.
     https://www.fpi.nsdl.co.in/web/Reports/Monthly.aspx
  2. NSDL DII report, latest day only -- equity flows by DII type (banks, insurance, MFs, AIFs,
     others). No month view exists, so DII history only builds up one run at a time.
     https://www.fpi.nsdl.co.in/web/Users/DIIGenerateReport.aspx?Rep=L
  3. NSE bulk and block deal files, latest trading day only -- the one daily STOCK-level signal:
     named buyers/sellers in trades of 0.5%+ of a company's equity (bulk) or large single-window
     trades (block). https://archives.nseindia.com/content/equities/{bulk,block}.csv

Flow figures are the equity, stock-exchange route (secondary market) -- the same basis as the
FII/DII numbers usually quoted in the news; FPI primary-market investment (IPOs, QIPs) is saved
alongside in its own column. NSDL figures are custodian-confirmed, so they can trail the exchanges'
same-evening provisional numbers by a day.

Everything here is best-effort: run_screener.py calls update_all() inside a try, and each source
is independent, so one failing (site down, layout change) never stops the others or the screener.
Saved to outputs/flows.csv (one row per date, FPI and DII columns side by side) and
outputs/deals.csv (one row per deal, de-duplicated -- the same day's file is re-read on Saturdays
and after a re-run). Deals are saved raw; FII/DII/Other classification happens at portal build
time (classify_client), so editing config.INSTITUTION_PATTERNS applies to past deals too.
------------------------------------------------------------------
"""

import io
import os
import re
import datetime as dt

import pandas as pd
import requests
from bs4 import BeautifulSoup

import time

from config import INSTITUTION_PATTERNS
import plog

log = plog.get("flows")

HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(HERE, "outputs")
FLOWS_CSV = os.path.join(OUTPUT_DIR, "flows.csv")
DEALS_CSV = os.path.join(OUTPUT_DIR, "deals.csv")

HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/120.0 Safari/537.36"}
FPI_MONTH_URL = "https://www.fpi.nsdl.co.in/web/Reports/Monthly.aspx"
DII_LATEST_URL = "https://www.fpi.nsdl.co.in/web/Users/DIIGenerateReport.aspx?Rep=L"
DEAL_URL = "https://archives.nseindia.com/content/equities/{}.csv"
DII_TYPES = {"MFs": "mf", "Insurance": "ins", "Bank": "bank", "AIFs": "aif", "Others": "oth"}
DEAL_COLUMNS = ["date", "kind", "symbol", "security", "client", "side", "qty", "price"]

_DATE = re.compile(r"^\d{2}-[A-Za-z]{3}-\d{4}$")


def _get(url: str, what: str) -> requests.Response:
    """GET with a status/timing log line; raises on HTTP errors like raise_for_status()."""
    t = time.monotonic()
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
    except requests.RequestException as e:
        log.error("%s: request failed after %.2fs: %s", what, time.monotonic() - t, e)
        raise
    elapsed = time.monotonic() - t
    if resp.status_code != 200:
        log.error("%s: HTTP %s in %.2fs (%s)", what, resp.status_code, elapsed, url)
        resp.raise_for_status()
    log.info("%s: HTTP 200 in %.2fs, %d bytes", what, elapsed, len(resp.content))
    return resp


def _num(s):
    """'16168.66' / '(490.00)' / '0' -> float (parentheses = negative), or None."""
    s = (s or "").replace(",", "").strip()
    neg = s.startswith("(") and s.endswith(")")
    try:
        v = float(s.strip("()"))
    except ValueError:
        return None
    return -v if neg else v


def _rows(html):
    """First table's rows as lists of cell texts, blank rows dropped."""
    table = BeautifulSoup(html, "lxml").select_one("table")
    if table is None:
        return []
    rows = [[c.get_text(" ", strip=True) for c in tr.select("td,th")] for tr in table.select("tr")]
    return [r for r in rows if any(r)]


def fetch_fpi_month() -> list:
    """[{date, fpi_buy, fpi_sell, fpi_net, fpi_primary_net}, ...] for every reporting day this month.
    Each day's block in NSDL's table starts with a row [date, instrument, route, buy, sell, net, ...];
    rows under it drop the leading date and/or instrument cell, so both are carried forward."""
    resp = _get(FPI_MONTH_URL, "NSDL FPI month report")
    out, date, instr = {}, None, None
    for r in _rows(resp.text):
        if _DATE.match(r[0]):
            date, r = dt.datetime.strptime(r[0], "%d-%b-%Y").date(), r[1:]
        if len(r) >= 6 and _num(r[2]) is not None and _num(r[1]) is None:   # [instrument, route, buy, sell, net, usd]
            instr, r = r[0], r[1:]
        if date is None or instr != "Equity" or len(r) < 4:
            continue
        route, buy, sell, net = r[0], _num(r[1]), _num(r[2]), _num(r[3])
        day = out.setdefault(date, {"date": date})
        if route.startswith("Stock Exchange"):
            day.update(fpi_buy=buy, fpi_sell=sell, fpi_net=net)
        elif route.startswith("Primary"):
            day["fpi_primary_net"] = net
    return [d for d in out.values() if "fpi_net" in d]


def fetch_dii_latest() -> dict:
    """{date, dii_buy, dii_sell, dii_net, dii_mf_net, dii_ins_net, ...} for NSDL's latest DII report day,
    equity / stock-exchange route only. {} if the page has no recognisable equity rows."""
    resp = _get(DII_LATEST_URL, "NSDL DII latest report")
    m = re.search(r"DII Report on (\d{2}-[A-Za-z]{3}-\d{4})", BeautifulSoup(resp.text, "lxml").get_text(" "))
    if not m:
        log.warning("NSDL DII latest report: no 'DII Report on <date>' heading found -- layout may have changed")
        return {}
    out, kind = {"date": dt.datetime.strptime(m.group(1), "%d-%b-%Y").date()}, None
    for r in _rows(resp.text):
        if len(r) == 7:                     # [type, instrument, route, buy, sell, net, usd] starts a DII type's block
            kind, r = r[0], r[1:]
        if len(r) >= 5 and r[0] == "Equity" and r[1].startswith("Stock Exchange"):
            buy, sell, net = _num(r[2]), _num(r[3]), _num(r[4])
            if kind == "Total":
                out.update(dii_buy=buy, dii_sell=sell, dii_net=net)
            elif kind in DII_TYPES:
                out[f"dii_{DII_TYPES[kind]}_net"] = net
    return out if "dii_net" in out else {}


def update_flows() -> str:
    """Merges this month's FPI days and the latest DII day into outputs/flows.csv (one row per date;
    a re-fetched date overwrites only its own source's columns). Returns a one-line summary."""
    old = pd.read_csv(FLOWS_CSV, parse_dates=["date"]) if os.path.exists(FLOWS_CSV) else pd.DataFrame(columns=["date"])
    old["date"] = pd.to_datetime(old["date"]).dt.date
    by_date = {r["date"]: r for r in old.to_dict("records")}
    notes = []
    for name, fetch in (("FPI", lambda: fetch_fpi_month()), ("DII", lambda: [d] if (d := fetch_dii_latest()) else [])):
        try:
            got = fetch()
        except Exception as e:
            log.error("%s flows failed: %s", name, e)
            notes.append(f"{name} failed ({e})")
            continue
        for rec in got:
            by_date.setdefault(rec["date"], {"date": rec["date"]}).update(rec)
        log.info("%s flows: %d day(s) parsed%s", name, len(got),
                 f", latest {max(r['date'] for r in got)}" if got else "")
        notes.append(f"{name} {len(got)} day(s)" + (f" to {max(r['date'] for r in got)}" if got else ""))
    if by_date:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        pd.DataFrame(sorted(by_date.values(), key=lambda r: r["date"])).to_csv(FLOWS_CSV, index=False)
    return ", ".join(notes)


def fetch_deals() -> pd.DataFrame:
    """Today's NSE bulk + block deal files as one frame with DEAL_COLUMNS (date as ISO string)."""
    frames = []
    for kind in ("bulk", "block"):
        resp = _get(DEAL_URL.format(kind), f"NSE {kind} deals")
        df = pd.read_csv(io.StringIO(resp.text))
        df.columns = [c.strip() for c in df.columns]
        # a day with no deals comes as a single "NO RECORDS" row (seen after the 2026 Muhurat session)
        df = df[pd.to_datetime(df["Date"].astype(str).str.strip(), format="%d-%b-%Y", errors="coerce").notna()]
        if df.empty:
            log.info("NSE %s deals: no deal rows in file (no-records day)", kind)
            continue
        log.info("NSE %s deals: %d rows", kind, len(df))
        frames.append(pd.DataFrame({
            "date": pd.to_datetime(df["Date"].str.strip(), format="%d-%b-%Y").dt.date.astype(str),
            "kind": kind, "symbol": df["Symbol"].str.strip(), "security": df["Security Name"].str.strip(),
            "client": df["Client Name"].str.strip().str.replace(r"\s+", " ", regex=True),
            "side": df["Buy/Sell"].str.strip().str.upper(),
            "qty": pd.to_numeric(df["Quantity Traded"], errors="coerce"),
            "price": pd.to_numeric(df["Trade Price / Wght. Avg. Price"], errors="coerce")}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=DEAL_COLUMNS)


def update_deals() -> str:
    """Appends today's deals to outputs/deals.csv, dropping exact repeats. Returns a one-line summary."""
    new = fetch_deals()
    old = pd.read_csv(DEALS_CSV) if os.path.exists(DEALS_CSV) else pd.DataFrame(columns=DEAL_COLUMNS)
    merged = pd.concat([old, new], ignore_index=True).drop_duplicates(DEAL_COLUMNS)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    merged.sort_values(["date", "kind", "symbol"]).to_csv(DEALS_CSV, index=False)
    days = sorted(new["date"].unique())
    return f"deals {len(new)} on {', '.join(days) or 'no date'} ({len(merged) - len(old)} new)"


_PATTERNS = {k: [re.compile(p, re.I) for p in v] for k, v in INSTITUTION_PATTERNS.items()}


def classify_client(name: str) -> str:
    """'DII' / 'FII' / 'Other' from the client name alone -- see config.INSTITUTION_PATTERNS."""
    for kind in ("DII", "FII"):
        if any(p.search(name or "") for p in _PATTERNS[kind]):
            return kind
    return "Other"


def update_all() -> str:
    """Both updates, each isolated from the other's failure. Returns a summary line for the run log."""
    parts = [update_flows()]
    try:
        parts.append(update_deals())
    except Exception as e:
        log.error("deals update failed: %s", e)
        parts.append(f"deals failed ({e})")
    log.info("flows update done: %s", "; ".join(parts))
    return "; ".join(parts)


if __name__ == "__main__":
    print(update_all())
