"""
fetch_sector_indices.py
------------------------------------------------------------------
Standalone fetch of every REAL NSE sector index in config.py's SECTOR_INDEX
mapping, into outputs/sector_idx/<security_id>.pkl -- the same fetch
run_screener.py now also does as part of its normal daily run (see its
own sector-index block, right after the Nifty 50 fetch). This script
exists so the cache can be populated (or refreshed) on demand, without
waiting for -- or re-running -- the full ~35-minute screener pipeline,
same reasoning as backfill_weeklyrsisma.py/backfill_poshmdaily.py being
their own scripts rather than folded into backfill.py.

Usage: python fetch_sector_indices.py
------------------------------------------------------------------
"""

import os
import pandas as pd

from dhan_helper import get_access_token, wait_for_network, fetch_history, throttle
from config import SECTOR_INDEX
from run_screener import OUTPUT_DIR
import plog

log = plog.get("sector_indices")


def main():
    wait_for_network(timeout_seconds=60)
    access_token = get_access_token()
    sector_idx_dir = os.path.join(OUTPUT_DIR, "sector_idx")
    os.makedirs(sector_idx_dir, exist_ok=True)
    ids = sorted({v["security_id"] for v in SECTOR_INDEX.values()})
    names_by_id = {}
    for name, v in SECTOR_INDEX.items():
        names_by_id.setdefault(v["security_id"], []).append(name)
    log.info("Fetching %d distinct sector indices (%d sector mappings)",
             len(ids), sum(len(v) for v in names_by_id.values()))
    ok = 0
    for i, security_id in enumerate(ids):
        throttle(i, every=1, seconds=1.5)  # every call, not every 3rd -- only 12 requests total here,
        # and the first run hit 429s at run_screener.py's default cadence, so be more conservative
        try:
            idx_df = fetch_history(access_token, security_id, days_back=2500,
                                    exchange_segment="IDX_I", instrument="INDEX",
                                    label=f"sector index {security_id}")
            pd.to_pickle(idx_df, os.path.join(sector_idx_dir, f"{security_id}.pkl"))
            ok += 1
            log.info("[%d/%d] sector index %s: %d bars, latest %s -- used by %s", i + 1, len(ids), security_id,
                     len(idx_df), idx_df.index[-1].date(), ", ".join(names_by_id[security_id]))
        except Exception as e:
            log.error("[%d/%d] sector index %s: failed (%s) -- used by %s", i + 1, len(ids), security_id, e,
                      ", ".join(names_by_id[security_id]))
    log.info("sector indices done: %d/%d fetched", ok, len(ids))


if __name__ == "__main__":
    main()
