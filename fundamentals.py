"""
fundamentals.py
------------------------------------------------------------------
Best-effort fundamentals score for a stock, scraped from Screener.in --
the standard public source for Indian equity fundamentals. Nothing in
this project's own data sources (Dhan's API is price/volume only) has
this, so there's no official feed here, just a website scrape.

That makes this inherently more fragile than the rest of the project:
Screener can change its page layout, rate-limit, or be briefly
unreachable. Every call here is wrapped so a failure on one stock
just skips it (returns {} / None) rather than breaking the run.

Used for AGFS, POS-HM and Super Momentum matches only (not the full Nifty 500),
both to keep this fast and to be a light, polite user of a public page
that isn't an API meant for bulk/scheduled use.

Score (0-100), weighted:
  35%  Screener's own pros/cons count        (their curated read of the filings)
  20%  Growth       (3yr compounded sales + profit growth, averaged)
  20%  Profitability (ROE)
  15%  Valuation    (Stock P/E, banded cheap-to-expensive -- not growth-adjusted)
  10%  Ownership    (promoter holding level, a big 1-year drop, and pledge %)
None of this is investment advice -- it's a rough, transparent ranking of what's
on Screener's page today, nothing more.

Also reports forward_pe_proxy -- an estimate, not a real forward P/E, and NOT part of the
score above (see forward_pe_proxy() for why real analyst-consensus estimates aren't available
to this project, and what this extrapolation actually is instead).
------------------------------------------------------------------
"""

import logging
import re
import time

import requests
from bs4 import BeautifulSoup

import plog

log = plog.get("screener")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/120.0 Safari/537.36"}
BASE = "https://www.screener.in/company/{}/{}"
REQUEST_DELAY = 2.5   # seconds between fetches -- a public page, not an API meant for bulk hits


def _get_html(symbol: str) -> str:
    for variant in ("consolidated/", ""):   # smaller companies often only have a standalone page
        url = BASE.format(symbol, variant)
        t = time.monotonic()
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
        except requests.RequestException as e:
            log.warning("screener %s %s: request failed after %.2fs: %s",
                        symbol, variant or "standalone", time.monotonic() - t, e)
            continue
        ok = resp.status_code == 200 and "top-ratios" in resp.text
        if ok:
            log.info("screener %s %s: HTTP 200 in %.2fs, page parsed",
                     symbol, variant or "standalone", time.monotonic() - t)
            return resp.text
        # a 404 on the consolidated variant is normal (standalone-only company); anything else is worth seeing
        level = logging.INFO if (variant and resp.status_code == 404) else logging.WARNING
        log.log(level, "screener %s %s: HTTP %s in %.2fs, no usable page (no top-ratios box)",
                symbol, variant or "standalone", resp.status_code, time.monotonic() - t)
    return None


def _num(s) -> float:
    """'55.2' / '₹85,639Cr.' / '13.6%' / '-3%' -> float, or None."""
    if not s:
        return None
    m = re.search(r"-?[\d,]+\.?\d*", str(s).replace(",", ""))
    return float(m.group()) if m else None


def _parse_ratios(soup) -> dict:
    tr = soup.select_one("#top-ratios")
    if not tr:
        return {}
    out = {}
    for li in tr.select("li"):
        name, val = li.select_one(".name"), li.select_one(".value")
        if name and val:
            out[name.get_text(strip=True)] = val.get_text(strip=True)
    return out


def _parse_growth(soup) -> dict:
    """Compounded Sales/Profit Growth tables -> {'sales_3y':..,'sales_5y':..,'profit_3y':..,'profit_5y':..}."""
    out = {}
    for tbl in soup.select("table.ranges-table"):
        th = tbl.select_one("th")
        label = th.get_text(strip=True) if th else ""
        key = "sales" if "Sales" in label else "profit" if "Profit" in label else None
        if not key:
            continue
        for row in tbl.select("tr"):
            cells = [c.get_text(strip=True) for c in row.select("td")]
            if len(cells) == 2 and cells[0].startswith(("3 Years", "5 Years")):
                span = "3y" if cells[0].startswith("3 Years") else "5y"
                out[f"{key}_{span}"] = _num(cells[1])
    return out


def _parse_shareholding(soup) -> dict:
    """Latest promoter %, promoter % ~1 year back (4 quarters), and pledge % (0 if none mentioned)."""
    out = {"promoter_pct": None, "promoter_pct_1y_ago": None, "pledge_pct": 0.0}
    sh = soup.select_one("#shareholding")
    if not sh:
        return out
    rows = sh.select("table.data-table tr")
    prom_row = next((r for r in rows if r.select_one("td") and "Promoter" in r.select_one("td").get_text()), None)
    if prom_row:
        vals = [v for c in prom_row.select("td")[1:] if (v := _num(c.get_text(strip=True))) is not None]
        if vals:
            out["promoter_pct"] = vals[-1]
            out["promoter_pct_1y_ago"] = vals[max(0, len(vals) - 5)] if len(vals) > 1 else None
    m = re.search(r"(\d+\.?\d*)%\s*pledge", sh.get_text(" "), re.I)
    if m:
        out["pledge_pct"] = float(m.group(1))
    return out


HOLDING_QUARTERS = 8   # quarters of FII/DII/promoter history kept per stock (Screener shows ~12)


def _parse_holding_history(soup) -> dict:
    """Quarterly shareholding pattern (Screener's "Quarterly" tab): {"quarters": ["Dec 2024", ...],
    "promoters": [...], "fii": [...], "dii": [...]}, oldest first, last HOLDING_QUARTERS quarters,
    each value a % of equity or None where that quarter's cell is blank. {} if the table is missing."""
    table = soup.select_one("#quarterly-shp table")
    if not table:
        return {}
    quarters = [th.get_text(strip=True) for th in table.select("thead th")][1:]
    out = {"quarters": quarters[-HOLDING_QUARTERS:]}
    for key, label in (("promoters", "Promoter"), ("fii", "FII"), ("dii", "DII")):
        row = next((r for r in table.select("tbody tr")
                    if r.select_one("td") and r.select_one("td").get_text(strip=True).startswith(label)), None)
        vals = [_num(c.get_text(strip=True)) for c in row.select("td")[1:]] if row else []
        out[key] = (vals + [None] * len(quarters))[:len(quarters)][-HOLDING_QUARTERS:]
    return out


def _parse_pros_cons(soup):
    return ([li.get_text(strip=True) for li in soup.select(".pros li")],
            [li.get_text(strip=True) for li in soup.select(".cons li")])


def forward_pe_proxy(pe, profit_growth_3y):
    """
    NOT a real forward P/E. A real one is Price / analyst-consensus EPS estimate for the next
    12 months -- no source available to this project has that (Screener.in doesn't publish
    estimates, investing.com blocks scripted access, NSE doesn't carry them, and Screener's own
    "Order Book Outstanding" line -- a legitimate input analysts use for order-book-driven
    sectors -- is paywalled behind a login). This is a simple extrapolation instead: trailing P/E
    divided by (1 + recent profit growth), i.e. "if the last 3 years' growth rate continues".
    It's most misleading exactly where that's least likely: unusually high growth (often a low
    prior-year base, not a repeatable rate) or a swing through breakeven.
    """
    if pe is None or pe <= 0 or profit_growth_3y is None:
        return None
    denom = 1 + profit_growth_3y / 100
    return round(pe / denom, 1) if denom > 0 else None


def fetch_market_cap(symbol: str) -> float:
    """Market cap in Rs crore, from Screener.in's top-ratios box ("Market Cap", e.g. "₹16,59,089Cr."),
    or None if the page couldn't be read or has no such figure. Lighter than fetch()/fetch_scored()
    -- skips growth, shareholding and pros/cons parsing -- since this runs across the full Nifty 500
    universe daily for market-cap classification (see dhan_helper.get_market_caps), not just
    AGFS/POS-HM/Super Momentum/Swing Blast/Swing Blast Lenient/Weekly RSI-SMA matches."""
    return fetch_market_cap_and_holding(symbol)[0]


def fetch_market_cap_and_holding(symbol: str):
    """(market cap in Rs crore or None, quarterly holding history dict or {}) from ONE page fetch --
    lets the daily full-universe market-cap pass also collect FII/DII history for the portal's
    FII / DII tab without a second ~20-minute scrape. See _parse_holding_history for the dict."""
    html = _get_html(symbol)
    if not html:
        return None, {}
    soup = BeautifulSoup(html, "lxml")
    return _num(_parse_ratios(soup).get("Market Cap")), _parse_holding_history(soup)


def fetch(symbol: str) -> dict:
    """Best-effort fundamentals snapshot for one NSE symbol, or {} if the page couldn't be read."""
    html = _get_html(symbol)
    if not html:
        return {}
    soup = BeautifulSoup(html, "lxml")
    ratios, growth, hold = _parse_ratios(soup), _parse_growth(soup), _parse_shareholding(soup)
    pros, cons = _parse_pros_cons(soup)
    pe, profit_growth_3y = _num(ratios.get("Stock P/E")), growth.get("profit_3y")
    return {
        "symbol": symbol,
        "pe": pe, "roe": _num(ratios.get("ROE")), "roce": _num(ratios.get("ROCE")),
        "sales_growth_3y": growth.get("sales_3y"), "profit_growth_3y": profit_growth_3y,
        "forward_pe_proxy": forward_pe_proxy(pe, profit_growth_3y),
        "promoter_pct": hold["promoter_pct"],
        "promoter_change_1y": (None if hold["promoter_pct"] is None or hold["promoter_pct_1y_ago"] is None
                                else round(hold["promoter_pct"] - hold["promoter_pct_1y_ago"], 2)),
        "pledge_pct": hold["pledge_pct"],
        "n_pros": len(pros), "n_cons": len(cons), "pros": pros, "cons": cons,
    }


def _band(v, bands, default=50):
    """bands: [(threshold, score), ...] sorted descending by threshold; first v >= threshold wins."""
    if v is None:
        return default
    for th, sc in bands:
        if v >= th:
            return sc
    return bands[-1][1]


def score(f: dict) -> dict:
    """0-100 composite + per-factor breakdown, or None if there's too little data to say anything."""
    if not f or (f.get("n_pros", 0) + f.get("n_cons", 0) == 0 and f.get("roe") is None and f.get("pe") is None):
        return None

    pros_cons = max(0, min(100, 50 + (f["n_pros"] - f["n_cons"]) * 10))
    roe = _band(f.get("roe"), [(20, 100), (15, 80), (10, 60), (5, 40)], default=20)
    gvals = [v for v in (f.get("sales_growth_3y"), f.get("profit_growth_3y")) if v is not None]
    growth = _band(sum(gvals) / len(gvals), [(20, 100), (10, 75), (0, 50)], default=20) if gvals else 50
    pe = f.get("pe")
    valuation = 50 if pe is None or pe <= 0 else _band(-pe, [(-15, 90), (-25, 75), (-40, 55), (-60, 35)], default=20)
    prom = f.get("promoter_pct")
    ownership = 50 if prom is None else _band(prom, [(50, 80), (25, 60), (0, 40)], default=40)
    if (f.get("promoter_change_1y") or 0) <= -5:      # a meaningful promoter-holding drop within a year
        ownership -= 20
    ownership = max(0, min(100, ownership - min(50, f.get("pledge_pct", 0) * 1.5)))   # pledge: hard, escalating penalty

    total = round(0.35 * pros_cons + 0.20 * growth + 0.20 * roe + 0.15 * valuation + 0.10 * ownership, 1)
    return {"score": total, "pros_cons": round(pros_cons, 1), "growth": round(growth, 1),
            "profitability": round(roe, 1), "valuation": round(valuation, 1), "ownership": round(ownership, 1)}


def fetch_scored(symbol: str) -> dict:
    """fetch() + score() combined -- {} if unreadable, else the fetch() dict with a "score" sub-dict added."""
    f = fetch(symbol)
    if not f:
        return {}
    s = score(f)
    if s is None:
        return {}
    return {**f, **s}
