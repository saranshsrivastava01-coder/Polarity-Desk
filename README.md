# Nifty 500 S/R Role-Reversal Screener (Dhan)

Scans the Nifty 500 on daily, weekly and monthly timeframes for stocks
where a support level has just flipped into resistance (or vice versa) —
i.e. a confirmed breakout followed by a successful retest. See
`sr_flip.py` for the detection logic itself.

## Files

| File | Purpose |
|---|---|
| `sr_flip.py` | Core algorithm — pivots, zone clustering, breakout/retest, scoring |
| `dhan_helper.py` | Dhan data fetching (REST) + Nifty 500 symbol list + security-id lookup |
| `generate_token.py` | Refreshes the daily access token — fully unattended, no login step |
| `run_screener.py` | Main entry point — run this on the 5 PM schedule |
| `requirements.txt` | Python dependencies |

## One-time setup

1. On web.dhan.co: **My Profile → Access DhanHQ APIs**
   - Note your **Client ID**.
   - Set up **TOTP** (scan the QR with an authenticator app; most apps
     let you export/view the raw shared secret, which is what you need
     — not just the 6-digit codes it displays).
   - Confirm your **Data APIs** subscription is active — historical
     data needs this separately from the free Trading APIs. Pricing
     and status are shown on the platform; check what's current there.
2. `pip install -r requirements.txt`
3. Set environment variables (shell profile or a `.env` you load first):
   ```
   export DHAN_CLIENT_ID=your_client_id
   export DHAN_PIN=your_6_digit_pin
   export DHAN_TOTP_SECRET=your_totp_shared_secret
   ```
   Treat `DHAN_PIN` and `DHAN_TOTP_SECRET` like passwords — env vars
   only, never hardcoded or committed anywhere.

## Daily workflow

Dhan access tokens are valid ~24 hours, but unlike Kite there's no
interactive login required — `generate_token.py` uses Dhan's official
TOTP endpoint to mint a new one entirely from the command line.

1. **Once a day**, run:
   ```
   python generate_token.py
   ```
   This can itself be scheduled (e.g. cron at 6 AM) — no manual step
   needed at all once the env vars are set.

2. **At 5 PM**, `run_screener.py` runs automatically and writes
   `outputs/sr_flips_<timestamp>.csv`, ranked by score, newest flips
   first.

## Scheduling (cron example, Linux/Mac)

```
# refresh token every morning
0 6 * * 1-5 cd /path/to/screener && /usr/bin/python3 generate_token.py >> token.log 2>&1

# run the screener at 5 PM on weekdays
0 17 * * 1-5 cd /path/to/screener && /usr/bin/python3 run_screener.py >> screener.log 2>&1
```

**Windows (Task Scheduler)**: create two Basic Tasks the same way —
one at 6:00 AM running `generate_token.py`, one at 5:00 PM running
`run_screener.py` — both with "Start in" set to the screener folder.

## Tuning

All the knobs live as function arguments in `sr_flip.py`:

- `left`/`right` (swing detection) — larger = fewer, more significant pivots
- `atr_mult`/`min_pct` (zone clustering) — wider = fewer, chunkier zones
- `breakout_buffer_atr` — how far past a zone price must close to count as a real break
- `retest_lookback` — how many bars to wait for the retest
- `vol_mult` — how much above-average volume counts as breakout confirmation
- `RECENT_FLIP_WINDOW` in `run_screener.py` — how "fresh" a flip has to be to get reported

Back-test changes to these before relying on the scores for sizing or
entries — this is pattern recognition, not a guaranteed signal.

## Notes

- **Rate limits**: Dhan's Data APIs are throttled; `dhan_helper.throttle()`
  paces the loop across ~500 symbols with a conservative default. Check
  Dhan's current rate-limit docs (Annexure page) and tune `every`/`seconds`
  if you see HTTP 429s. A full scan will take a few minutes, not seconds.
- **Scrip master schema**: `build_security_id_map()` matches Dhan's CSV
  columns by substring rather than an exact hardcoded name, since that
  schema has shifted before. If it ever raises a "couldn't identify
  columns" error, the message will print the actual columns so you can
  adjust the substrings.
- The Nifty 500 constituent list is pulled live from NSE's archive each
  run, so it stays current with index rebalances automatically.
- FRVP/volume-profile confluence: `score_flip()` has a `vp_confluence`
  flag ready to wire up — if you want to reuse the POC/VAH/VAL logic
  from your existing Donchian+FRVP Pine Script, that's the natural
  place to plug it in (a flip level that lands on a high-volume node
  scores meaningfully higher).
