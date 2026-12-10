"""
history.py
------------------------------------------------------------------
Scan history: every scan is kept as its own file in outputs/history/
(never overwritten). One file = one scan:

  scan_<asof YYYYMMDD>_<run HHMMSS>_<source>.csv

  asof    = date of the last price bar the scan saw
  source  = live (run_screener.py) or backfill (backfill.py, rebuilt from
            cached prices with today's detector, so history is comparable)

If the same asof date has several files, the newest one wins when the
portal is built; the older files stay on disk.
------------------------------------------------------------------
"""

import os
import re
import glob
import datetime as dt
import pandas as pd

HISTORY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs", "history")
COLUMNS = ["symbol", "timeframe", "level", "flip", "score", "touches", "vol_confirmed",
           "breakout_date", "retest_date"]
MOM_COLUMNS = ["symbol", "strategy", "rsi_d", "rsi_w", "rsi_m", "close", "ema20", "wk_chg"]
POSHM_COLUMNS = ["symbol", "cap", "rsi_w", "wr_w", "cci_w", "close"]
POSHM_DAILY_COLUMNS = ["symbol", "cap", "rsi_d", "wr_d", "cci_d", "close"]
SUPERMOM_COLUMNS = ["symbol", "cap", "close", "rsi", "vol_avg", "beta", "rs_1w", "rs_1m", "macd_gap"]
SWINGBLAST_COLUMNS = ["symbol", "cap", "close", "ema20", "ema50", "ema100", "ema200", "macd_hist", "obv_ratio"]
MOMBURSTLENIENT_COLUMNS = ["symbol", "cap", "close", "ema20", "ema50", "ema200", "macd_hist", "obv_ratio"]
WEEKLYRSISMA_COLUMNS = ["symbol", "cap", "rsi_w", "close", "sma_w", "dist_abs", "dist_pct"]
FUND_COLUMNS = ["symbol", "source", "score", "pros_cons", "growth", "profitability", "valuation", "ownership",
                "pe", "forward_pe_proxy", "roe", "sales_growth_3y", "profit_growth_3y", "promoter_pct",
                "promoter_change_1y", "pledge_pct", "n_pros", "n_cons", "pros", "cons"]
COLUMN_SETS = {"scan": COLUMNS, "mom": MOM_COLUMNS, "poshm": POSHM_COLUMNS, "poshmdaily": POSHM_DAILY_COLUMNS,
               "supermom": SUPERMOM_COLUMNS, "swingblast": SWINGBLAST_COLUMNS, "momburstlenient": MOMBURSTLENIENT_COLUMNS,
               "weeklyrsisma": WEEKLYRSISMA_COLUMNS, "fund": FUND_COLUMNS}


def save_scan(rows, asof: dt.date, source: str, run_stamp: str = None,
              prefix: str = "scan", columns=None) -> str:
    """prefix "scan" = CIP flips; "mom" = GFS/AGFS; "poshm" = POS-HM; "poshmdaily" = POS-HM Daily;
    "supermom" = Super Momentum; "swingblast" = Swing Blast; "momburstlenient" = Swing Blast Lenient;
    "weeklyrsisma" = Weekly RSI-SMA."""
    os.makedirs(HISTORY_DIR, exist_ok=True)
    run_stamp = run_stamp or dt.datetime.now().strftime("%H%M%S")
    path = os.path.join(HISTORY_DIR, f"{prefix}_{asof:%Y%m%d}_{run_stamp}_{source}.csv")
    columns = columns or COLUMN_SETS.get(prefix, COLUMNS)
    df = pd.DataFrame(rows, columns=columns)
    if not df.empty:
        sort_col = next((c for c in ("score", "cci_w", "cci_d", "beta", "macd_hist", "rsi_w") if c in df.columns), None)
        if sort_col:
            df = df.sort_values(sort_col, ascending=False)
        elif "strategy" in df.columns:
            df = df.sort_values(["strategy", "rsi_w"], ascending=False)
    df.to_csv(path, index=False)
    return path


def load_scans(prefix: str = "scan") -> list:
    """[{asof: date, source, file, df}] one per asof date (newest file wins), oldest first."""
    best = {}
    for p in glob.glob(os.path.join(HISTORY_DIR, f"{prefix}_*.csv")):
        m = re.match(rf"{prefix}_(\d{{8}})_(\d{{6}})_(\w+)\.csv", os.path.basename(p))
        if not m:
            continue
        key = (m.group(2), os.path.getmtime(p))
        d = m.group(1)
        if d not in best or key > best[d][0]:
            best[d] = (key, p, m.group(3), m.group(2))
    out = []
    for d in sorted(best):
        _, p, src, hms = best[d]
        out.append({"asof": dt.datetime.strptime(d, "%Y%m%d").date(), "source": src, "file": p,
                    # when the scan was saved: the file's mtime (the run's completion), e.g. "09 Dec 2026 17:59:41"
                    "time": dt.datetime.fromtimestamp(best[d][0][1]).strftime("%d %b %Y %H:%M:%S"),
                    "df": pd.read_csv(p)})
    return out
