# Running the signal bot in the cloud (Render free plan)

The same live engine as the PC (`python -m quant_engine run`: London breakout + Strategy 3 previous-month
high + Strategy 4 D1/H4 trend pullback, paper signals, shared 0.5% / 1% risk ledger, Telegram) runs on
Render without MetaTrader 5. **Signals only: nothing in the cloud can place, change or close an order.**

What is different from the PC:

| | PC (MT5) | Cloud (Render) |
|---|---|---|
| Prices | your broker through MT5 | OANDA demo (or Twelve Data) REST API |
| Account balance | from MT5 | `engine.yaml` `live.balance_fallback` ($500) |
| Spread used | broker's live spread | your broker spread, 0.08 (`feed.yaml` `broker_spread_points`) |
| State (sent signals) | `data/` on your disk | `data/` + copy in a free Postgres (Neon) |
| Dashboard | http://localhost:8501 | https://YOUR-APP.onrender.com (password) |

The PC version keeps working exactly as before: `feed.yaml` says `source: mt5`, and only the
`QE_FEED` environment variable (set on Render) switches to a REST feed.

---

## Setup, step by step (phone is fine)

You need 4 free accounts: a price feed, Neon, Render and UptimeRobot. Telegram you already have.
Keep a notes app open to paste the keys into as you go. Never post them in chat or in GitHub.

### 1. Price feed: OANDA demo (first choice)

1. Open https://www.oanda.com and choose **Try a free demo** (practice account). Sign up with email.
   *If OANDA does not accept India as your country of residence, skip to 1b (Twelve Data).*
2. Log in to the demo account (the "fxTrade Practice" / hub page), open **Manage API Access** (sometimes under
   *Tools* > *API*) and press **Generate**. Copy the token: this is `OANDA_API_TOKEN`.
3. Nothing else is needed. The bot only reads XAU_USD candles; it never uses the account.

### 1b. Price feed: Twelve Data (backup, if OANDA does not work for you)

1. Sign up at https://twelvedata.com (free Basic plan, email only).
2. Copy the API key from the dashboard: this is `TWELVEDATA_API_KEY`.
3. In step 3 below set `QE_FEED` to `twelvedata` instead of `oanda`.

Free plan limits: 8 requests a minute, 800 a day. The bot uses about 300 a day plus about 75 for the
3-year history the first time it starts (that first download takes about 10 minutes because of the
8-per-minute limit). After a restart, the saved history (step 2) is reused.

### 2. Free database: Neon (keeps your signals when Render restarts)

Render's free disk is wiped on every restart. Without a database the bot forgets which signals it sent.

1. Open https://neon.com and **Sign up** (Google or GitHub login is quickest; no card needed).
2. Create a project: any name, region **AWS Asia Pacific (Singapore)**.
3. On the project page press **Connect**, and copy the connection string that starts with
   `postgresql://...` (keep `?sslmode=require` at the end). This is `DATABASE_URL`.

### 3. Render (runs the bot)

1. Open https://render.com, **Get Started**, sign up **with GitHub** (the same account that owns
   `ezstrategy/trading-bot`) and allow Render to see that repository.
2. **New +** > **Blueprint**, choose `ezstrategy/trading-bot`. Render reads `render.yaml`
   (branch `claude/project-thread-nxegj8`, the branch the live code is merged into).
3. Render asks for the secret values. Paste:
   - `OANDA_API_TOKEN` (or leave empty if you use Twelve Data)
   - `TWELVEDATA_API_KEY` (leave empty if you use OANDA)
   - `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (the same as in your PC `.env`)
   - `DATABASE_URL` from Neon
   - `DASHBOARD_PASSWORD`: make one up (the dashboard is on the internet, this protects it)
   - If you use Twelve Data, change `QE_FEED` from `oanda` to `twelvedata`.
4. Press **Apply**. The first build takes a few minutes. When it says **Live**, copy the address at the top,
   like `https://xauusd-signals.onrender.com`.
5. Open `https://xauusd-signals.onrender.com/health` in the phone browser. In the first minutes you see
   `"phase": "downloading history"`; after that `"phase": "running"` and `"ok": true`.
6. Open the address itself for the dashboard. Log in with any user name and your `DASHBOARD_PASSWORD`.

### 4. UptimeRobot (keeps the free service awake and warns you if it breaks)

Render stops a free service after 15 minutes without visitors. UptimeRobot visits it every 5 minutes.

1. Sign up at https://uptimerobot.com (free).
2. **New monitor** > type **HTTP(s)**, URL `https://xauusd-signals.onrender.com/health`, interval **5 minutes**.
3. Keep e-mail alerts on. `/health` answers an error (503) when the engine has not worked for 15 minutes
   or, while gold is trading, the newest candle is more than 15 minutes old. Then you get an e-mail.

### 5. Switching from the PC

Run only **one** bot at a time with the same Telegram chat, or every signal arrives twice.
When the cloud `/health` shows `"ok": true`, close the PC engine window (or stop `start_signals.bat`).
To go back, start the PC engine again and suspend the Render service (Render > service > **Suspend**).

The cloud bot starts with its own empty signal history: signals the PC sent earlier are not followed up
in the cloud. Do the switch when no PC signal is still open, for example after the 16:00 New York close.

---

## How it works

* `python -m quant_engine cloud` starts the dashboard web server at once, then a background thread
  restores state from Neon, loads candles from the feed and runs the engine every 10 seconds
  (`src/quant_engine/cloud/app.py`).
* `src/quant_engine/feeds/`: the feed collector gives the engine the same `bars()` as MT5. Candle times are
  open times in UTC. Only closed candles are used. M15 / H1 are built from M5 on the UTC grid and H4 on the
  17:00 New York grid, which is the grid of an MT5 broker on New York close. A higher-timeframe candle is
  only used once the clock is past its close **and** every M5 candle in it has arrived, so a late feed can
  never give a half-built H1/H4 candle.
* Feeds can only read candles: every request goes through `feeds/http.py`, which sends GET requests only
  and refuses any URL that is not a candle endpoint (OANDA order/trade/account URLs are refused before
  any request; `tests/test_feeds.py`).
* `/healthz` is Render's liveness check (always OK while the process runs, so Render never restarts a working
  bot because a feed is late). `/health` is for UptimeRobot (see step 4). Both are public; everything else
  needs the dashboard password.

### State kept across restarts (`feed.yaml` `cloud`)

| Files | Copied to Neon |
|---|---|
| `data/signals/messages.jsonl`, `data/open_risk.json` | in the same cycle they change (a message was sent, open risk moved) |
| `data/signals/state.json`, `data/breakout/` | with the next instant copy, else every 60 min |
| `data/feed/` (candle cache, a few MB) | every 6 h and at shutdown |

Render sends a shutdown signal before a restart or deploy, and the bot then copies everything once more.
On a hard crash, at most the last hour of engine bookkeeping is lost; every sent Telegram message and the
open-risk ledger are already saved.

Trade-off: copying every few minutes would keep the Neon database awake all the time and use up its free
100 compute-hours a month, because Neon's smallest compute counts 0.25 CU per hour awake. With these rules
it wakes about 25 times a day for 5 minutes each, roughly 15 CU-hours a month.

**Without `DATABASE_URL`** the bot still runs, but after each Render restart it starts with empty state:
* London breakout: a setup that already triggered is logged as "missed" (never sent late), but follow-ups
  for a setup sent before the restart are lost.
* Strategy 3 can send the same signal again if Render restarts within 2 hours of it (its live window), and
  Strategy 4 within 30 minutes.
* The open-risk ledger restarts at 0, so the 1% combined limit cannot see positions from before the restart.

### Feed prices vs your broker

* OANDA and Twelve Data are not your broker. Gold quotes from different providers usually differ by a few
  cents up to a few tenths of a dollar, more around news. Entry, stop and target levels in a cloud signal are
  computed on the feed's prices, so check them against your MT5 quote before acting. A breakout level that
  your broker touched but the feed missed (or the other way round) can create or miss a signal.
* OANDA's own XAU_USD spread is usually wider than your 0.08. By default the bot uses your broker's 0.08 in
  every cost and spread check (`spread_mode: broker`), because signals are meant for your broker account.
  Set `spread_mode: feed` to use OANDA's live spread instead.
* OANDA prices are bid prices (like MT5 charts). Twelve Data gives one price per candle without a spread.
  GUESS: Twelve Data candles are its composite XAU/USD price, so they may differ more from your broker than
  OANDA's.
* The account balance is not read from a broker: the bot sizes with `balance_fallback` ($500). If your
  balance changes, change `engine.yaml` `live.balance_fallback`.
* No backtest or performance figure changes: the strategies are the same code. Results of cloud signals
  are recorded separately from the PC record (different price source).

### Free plan limits to know

* Render free: 750 instance hours a month for the whole Render workspace. One service running all month
  uses about 744, so do not run a second free service. Render may restart a free service at any time;
  the bot restores its state from Neon and carries on.
* Render's free CPU is small. Measured in the build container on 3 years of synthetic M5 candles
  (217,000 candles): one full cycle with all three strategies took 0.9 s and the engine used 262 MB of
  memory. GUESS: on Render's free CPU (a fraction of one core) that cycle takes about 10 s once per new
  candle, so signals still go out within the same 5 minutes; memory with the web server should stay under
  the free 512 MB. If Render reports "out of memory",
  set `feed.yaml` `history_days` and `engine.yaml` `live.trend_pullback_history_days` lower (trend pullback
  then warms up for longer before its first signal).
* The dashboard's Market page computes features on the small cloud CPU and can take a minute to load.
  The Signals page is quick.
* `/health` does not know market holidays: on a holiday while gold is closed you may get a "feed late"
  e-mail. That is harmless.

### Commands (also work on any PC without MT5)

```
set QE_FEED=oanda & set OANDA_API_TOKEN=...      (Windows)    export QE_FEED=oanda OANDA_API_TOKEN=...  (Linux/macOS)
python -m quant_engine feed-check                 latest closed candles from the feed (UTC open times)
python -m quant_engine run --once --dry-run       one engine cycle on the feed, messages printed
python -m quant_engine cloud                      dashboard + /health + engine (what Render runs)
```
