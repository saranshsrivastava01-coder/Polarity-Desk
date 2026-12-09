# Polarity Desk — setup on your Mac

This scans the Nifty 500 every morning (CIP, GFS/AGFS, POS-HM, POS-HM Daily, Weekly RSI-SMA, and the
Weekly Liquidity Sweep) and builds `portal.html`, an interactive page you open in a browser.
The `outputs/` folder already holds price caches and scan history up to the date this copy was made,
so the portal has the same history from day one. Each daily run then adds to it.

## What you need

- A Mac with Python 3 (`python3 --version`; if missing: `brew install python`).
- A **Dhan** account with:
  - **Data APIs** subscription active (historical data needs it, separately from trading APIs).
  - **TOTP** enabled: web.dhan.co → My Profile → Access DhanHQ APIs → set up TOTP. When it shows
    the QR code, also save the **raw shared secret** (the text key, not the 6-digit codes). That
    secret is what `DHAN_TOTP_SECRET` needs.
  - Your **Client ID** and 6-digit **PIN**.

## Steps

1. Unzip `PolarityDesk` somewhere permanent (e.g. `~/PolarityDesk`). Don't move it after the
   cron job is set up, because the cron lines contain the folder's path.
2. In Terminal:
   ```
   cd ~/PolarityDesk
   bash setup.sh
   ```
   The first time, this creates the Python environment, installs packages and creates `.env`.
3. Open `.env` (e.g. `open -e .env`) and replace the three placeholder values with **your** Dhan
   Client ID, PIN and TOTP secret. Save.
4. Run `bash setup.sh` again. It tests your Dhan login and prints your exact cron lines.
5. Do a first full run (about 40 minutes; most of it is fetching market caps politely from Screener.in):
   ```
   cd ~/PolarityDesk && . ./.env && caffeinate -ims ./StockScreen/bin/python cron_runner.py
   ```
   Then `open portal.html`.
6. Schedule it: `crontab -e`, paste the two lines `setup.sh` printed, save.

## Make sure the 8 AM run actually happens

- **Mac asleep = no run.** cron does not catch up on missed times. Either leave the Mac awake, or
  schedule a wake just before the run:
  `sudo pmset repeat wakeorpoweron MTWRFS 07:55:00`
- **Folder permissions:** if the folder is in Downloads, Documents or Desktop, macOS blocks cron
  from reading it until you allow it: System Settings → Privacy & Security → Full Disk Access →
  add `/usr/sbin/cron`. (Or keep the folder in your home folder, e.g. `~/PolarityDesk`.)
- Check a morning's result with: `grep "$(date +%F)" outputs/cron_runner.log`
  "looks clean ... Done." means success. If the 8:00 run has many per-symbol errors (Dhan's data
  isn't always ready, or it rate-limits), it retries once at 8:30 by itself.

## Using the portal

- `portal.html` plus its `portal_data_*.js` files make up the whole page. Keep them together.
  Every run rebuilds them.
- Opened as a local file, everything works except two things that only work when the page is
  published as a Claude artifact. "Download as CSV" copies to the clipboard instead of saving a file,
  and the Settings tab can't save. To change a rule, edit `config.py` directly; the next run uses it.
- Optional: if you use Claude Code, you can ask it to publish `portal.html` (with all
  `portal_data_*.js` files) as a private artifact to view it on claude.ai.

## Files

| File | What it does |
|---|---|
| `cron_runner.py` | Daily entry point: token → screener → portal, with one 8:30 retry |
| `generate_token.py` | Gets a fresh Dhan access token from your TOTP (no login needed) |
| `run_screener.py` | Fetches prices and runs every screen, saves history and tracking |
| `build_portal.py` | Builds `portal.html` from `outputs/` (works offline) |
| `config.py` | Every screen's rule parameters, in one place |
| `weeklysweep.py`, `poshm.py`, `momentum.py`, `sr_flip.py`, ... | The individual screens |

Your `.env` and `access_token.json` hold your credentials and token. Never share them.
