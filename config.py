"""
config.py
------------------------------------------------------------------
Every tunable rule parameter across every screener, in one place.

Why this exists: the portal has a Settings tab where values here can be
edited and saved -- but the portal is a static page with no way to reach
this Mac, so saving there does NOT change anything by itself (see the
portal's Settings tab note). Saved values go to the artifact's own shared
data store; applying them means a Claude Code session reads that store
(via the ArtifactData tool, against this project's published artifact) and
rewrites the values below, then re-runs the pipeline. This file is that
single point of rewrite -- every screener module imports its constants
from here instead of hardcoding them locally, so one edit takes effect
everywhere a value is used, without hunting through multiple files.

Values below are the defaults every screener was built and tested against
in this project; changing them changes what each screener actually flags,
same as if the original hardcoded constants had been edited directly.
------------------------------------------------------------------
"""

CIP = {
    "recent_flip_window": 3,      # only report flips whose retest confirmed within the last N bars
    "swing_left": 3,               # bars on each side a high/low must beat to count as a swing point
    "swing_right": 3,
    "zone_atr_mult": 0.5,          # zone tolerance = max(zone_min_pct * price, zone_atr_mult * ATR)
    "zone_min_pct": 0.003,
    "breakout_buffer_atr": 0.3,    # close must clear the zone by this many ATRs to count as a breakout
    "retest_lookback": 15,         # bars after breakout to look for the level holding on retest
    "vol_mult": 1.3,               # breakout volume vs 20-day average, to count as "confirmed"
    "confirm_bars": 1,             # consecutive closes beyond the zone to confirm the breakout
    "tf_weight_daily": 1.0,        # score multiplier per timeframe (monthly > weekly > daily)
    "tf_weight_weekly": 1.5,
    "tf_weight_monthly": 2.0,
}

GFS_AGFS = {
    "rsi_n": 14,                   # RSI period, all three timeframes
    "rsi_momentum_min": 60,        # shared: monthly AND weekly RSI must both exceed this
    "gfs_daily_rsi_lo": 38,        # GFS: daily RSI must fall in [lo, hi]
    "gfs_daily_rsi_hi": 43,
    "agfs_daily_rsi_min": 60,      # AGFS: daily RSI must exceed this
    "agfs_ema_n": 20,              # AGFS: close must be above this daily EMA
}

POSHM = {
    "rsi_n": 14, "wr_n": 140, "cci_n": 200,        # weekly indicator periods
    "rsi_min": 70, "wr_min": -20, "cci_min": 100,  # weekly thresholds, all three must hold at once
}

POSHM_DAILY = {
    "rsi_n": 14, "wr_n": 140, "cci_n": 200,        # same periods as POSHM, but evaluated on daily bars
    "rsi_min": 65, "wr_min": -20, "cci_min": 100,  # daily thresholds, all three must hold at once
}

WEEKLY_RSI_SMA = {
    "rsi_n": 14, "sma_n": 10, "rsi_min": 60,   # weekly RSI period/threshold; weekly SMA period
}

MARKET_CAP = {
    "large_cap_min_cr": 20000,   # market cap (Rs crore) strictly above this = large
    "mid_cap_min_cr": 5000,      # at least this (and at most large_cap_min_cr) = mid; below = small
}

# Bulk/block deal client name -> investor type, for the portal's FII / DII tab (flows.classify_client).
# NSE's deal files carry only the client's name, not its category, so this is a best-effort name match:
# regexes tried case-insensitively, DII first (so e.g. "FRANKLIN TEMPLETON MUTUAL FUND", an Indian AMC,
# isn't caught by an FII pattern), then FII; anything matching neither is "Other" (individuals, brokers'
# proprietary desks, corporates -- and any FPI whose name gives no hint, e.g. many Mauritius vehicles).
# Add a pattern here when a name shows up in the wrong bucket; it applies to all saved deals on the
# next portal build, since classification happens at build time, not when deals are saved.
INSTITUTION_PATTERNS = {
    "DII": [r"MUTUAL\s*FUND", r"\bMF\b", r"INSURANCE", r"\bNPS TRUST\b", r"PENSION FUND MANAGEMENT",
            r"\bAIF\b", r"ALTERNATIVE INVESTMENT", r"PROVIDENT FUND"],
    "FII": [r"\bODI\b", r"\bFPI\b", r"\bPCC\b", r"\bPLC\b", r"\bSICAV\b", r"\bL\.?P\.?$", r"\bPTE\b",
            r"IRELAND", r"MAURITIUS", r"SINGAPORE", r"CAYMAN", r"LUXEMBOURG", r"EUROPE",
            r"NORGES BANK", r"GOVERNMENT PENSION FUND GLOBAL", r"ABU DHABI", r"MONETARY AUTHORITY",
            r"GOLDMAN SACHS", r"MORGAN STANLEY", r"CITIGROUP GLOBAL", r"BNP PARIBAS", r"SOCIETE GENERALE",
            r"MERRILL LYNCH", r"BOFA SECURITIES", r"J\.?\s*P\.?\s*MORGAN", r"NOMURA", r"\bUBS\b",
            r"VANGUARD", r"BLACKROCK", r"ISHARES", r"FIDELITY", r"INVESCO", r"ABERDEEN",
            r"PEAK XV"],   # Peak XV Partners (ex-Sequoia India): Mauritius FPI vehicles with no country in the name
}

# Portal sector name (NSE's industry grouping, as used everywhere else in this project) -> the real
# NSE sector index to benchmark that sector's stocks against, and its Dhan scrip-master security id
# (segment "I", exchange "NSE" -- looked up from https://images.dhan.co/api-data/api-scrip-master.csv,
# the same feed dhan_helper.py's NIFTY50_SECURITY_ID already comes from). User-supplied mapping
# (see chat), verified against Dhan's actual index list before use -- 7 of the 20 sectors below have
# no dedicated, Dhan-tradeable index (Capital Goods, Telecommunication, Consumer Services, Chemicals,
# Power, Construction, Construction Materials), so those fall back to Nifty 500 as a broad-market
# proxy, the same convention the user's own mapping already used for Textiles and Diversified.
SECTOR_INDEX = {
    "Healthcare":                          {"index": "Nifty Healthcare",           "security_id": "447"},
    "Textiles":                            {"index": "Nifty 500",                  "security_id": "19"},
    "Capital Goods":                       {"index": "Nifty 500",                  "security_id": "19"},   # no dedicated index on Dhan
    "Media Entertainment & Publication":   {"index": "Nifty Media",                "security_id": "30"},
    "Realty":                              {"index": "Nifty Realty",               "security_id": "34"},
    "Services":                            {"index": "Nifty Services Sector",      "security_id": "46"},
    "Telecommunication":                   {"index": "Nifty 500",                  "security_id": "19"},   # no dedicated index on Dhan
    "Automobile and Auto Components":      {"index": "Nifty Auto",                 "security_id": "14"},
    "Consumer Services":                   {"index": "Nifty 500",                  "security_id": "19"},   # no dedicated index on Dhan
    "Chemicals":                           {"index": "Nifty 500",                  "security_id": "19"},   # no dedicated index on Dhan
    "Oil Gas & Consumable Fuels":          {"index": "Nifty Oil and Gas",          "security_id": "470"},
    "Diversified":                         {"index": "Nifty 500",                  "security_id": "19"},
    "Consumer Durables":                   {"index": "Nifty Consumer Durable",     "security_id": "466"},
    "Financial Services":                  {"index": "Nifty Financial Services",   "security_id": "27"},   # FINNIFTY
    "Information Technology":              {"index": "Nifty IT",                   "security_id": "29"},
    "Metals & Mining":                     {"index": "Nifty Metal",                "security_id": "31"},
    "Power":                               {"index": "Nifty 500",                  "security_id": "19"},   # no dedicated index on Dhan
    "Fast Moving Consumer Goods":          {"index": "Nifty FMCG",                 "security_id": "28"},
    "Construction":                        {"index": "Nifty 500",                  "security_id": "19"},   # no dedicated index on Dhan
    "Construction Materials":              {"index": "Nifty 500",                  "security_id": "19"},   # no dedicated index on Dhan (Nifty Cement not on Dhan)
}

# Same 20 portal sectors -> a GLOBAL benchmark: the MSCI ACWI sector/category each one falls under,
# tracked here by its iShares global sector ETF (ticker on NYSE Arca). Dhan has no non-Indian
# instruments, so these are fetched separately via Yahoo Finance (fetch_global_sector_etfs.py /
# yfinance) -- see outputs/global_sector_idx/<ticker>.pkl. User-supplied mapping (see chat, table
# researched against iShares/MSCI's own published category lists); "index" is the display name shown
# in the portal, "ticker" the ETF actually fetched. Several sectors intentionally share a broad proxy
# ETF where MSCI ACWI has no dedicated sub-index that fits (e.g. Diversified -> ACWI itself; Services
# -> Global Industrials, since "no one index fits all services" per the source table).
GLOBAL_SECTOR_INDEX = {
    "Healthcare":                          {"index": "iShares Global Healthcare (IXJ)",              "ticker": "IXJ"},
    "Textiles":                            {"index": "iShares Global Consumer Discretionary (RXI)",  "ticker": "RXI"},   # broad proxy; no dedicated textiles ETF
    "Capital Goods":                       {"index": "iShares Global Industrials (EXI)",             "ticker": "EXI"},   # broader than capital goods
    "Media Entertainment & Publication":   {"index": "iShares Global Comm Services (IXP)",           "ticker": "IXP"},   # includes telecom too
    "Realty":                              {"index": "iShares Global REIT (REET)",                   "ticker": "REET"},  # REIT proxy; weak match for Indian developers
    "Services":                            {"index": "iShares Global Industrials (EXI)",             "ticker": "EXI"},   # no single index fits all services
    "Telecommunication":                   {"index": "iShares Global Comm Services (IXP)",           "ticker": "IXP"},   # broader than telecom alone
    "Automobile and Auto Components":      {"index": "iShares Global Consumer Discretionary (RXI)",  "ticker": "RXI"},   # broad proxy; no dedicated auto ETF
    "Consumer Services":                   {"index": "iShares Global Consumer Discretionary (RXI)",  "ticker": "RXI"},
    "Chemicals":                           {"index": "iShares Global Materials (MXI)",               "ticker": "MXI"},   # broad proxy; no dedicated chemicals ETF
    "Oil Gas & Consumable Fuels":          {"index": "iShares Global Energy (IXC)",                  "ticker": "IXC"},
    "Diversified":                         {"index": "iShares MSCI ACWI (ACWI)",                     "ticker": "ACWI"},  # no single sector benchmark fits
    "Consumer Durables":                   {"index": "iShares Global Consumer Discretionary (RXI)",  "ticker": "RXI"},   # broader than consumer durables
    "Financial Services":                  {"index": "iShares Global Financials (IXG)",              "ticker": "IXG"},
    "Information Technology":              {"index": "iShares Global Tech (IXN)",                    "ticker": "IXN"},   # includes hardware/semis, broader than IT services
    "Metals & Mining":                     {"index": "iShares Global Materials (MXI)",               "ticker": "MXI"},   # broad proxy; no dedicated metals/mining ETF
    "Power":                               {"index": "iShares Global Utilities (JXI)",               "ticker": "JXI"},
    "Fast Moving Consumer Goods":          {"index": "iShares Global Consumer Staples (KXI)",        "ticker": "KXI"},
    "Construction":                        {"index": "iShares Global Industrials (EXI)",             "ticker": "EXI"},   # broad construction proxy
    "Construction Materials":              {"index": "iShares Global Materials (MXI)",               "ticker": "MXI"},   # broad proxy; no dedicated cement ETF
}
