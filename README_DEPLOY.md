# Sable Claim Engine v2

Multi-file rewrite of the old single-file bot. Same pipeline, harder engine,
real CLI, cleaner Telegram UI, and SQLite storage that survives redeploys.

```
sable_claim/
├── main.py                  # entry: bot by default, CLI passthrough
├── cli.py                   # sable CLI (doctor/panels/keys/run/check/stats/export)
├── requirements.txt
├── Procfile / railway.json / Dockerfile
├── env.example.txt
└── sable/
    ├── config.py            # env → typed config
    ├── utils.py             # phone normalize, retry, formatting
    ├── crypto.py            # request signing
    ├── store.py             # sqlite: vouchers, attempts, devices, settings
    ├── solver.py            # turnstile pool: balance-aware, failover, cooldown
    ├── client.py            # woohoo API with retries
    ├── firebase.py          # panel reader + phone ranking + otp scan
    ├── otp.py               # ranked otp extraction
    ├── claim.py             # voucher parsing
    ├── engine.py            # the pipeline
    ├── logbus.py            # ring buffer + file log
    ├── health.py            # /health /metrics /stats
    └── telegram_ui/
        ├── bot.py           # handlers
        ├── keyboards.py     # inline keyboards
        └── views.py         # rendered screens
```

## what changed vs v1

| area | v1 | v2 |
|---|---|---|
| files | one 1.2k-line script | 14 modules, one job each |
| storage | json + txt + sqlite mixed | sqlite WAL + unique index on mobile |
| retries | none | client retries 429/5xx, solver failover |
| numbers | fired blind | ranked by confidence + recency, persisted attempts, TTL skip |
| panels | one pass only | continuous rounds, dead-panel cooldown |
| solver | round-robin | balance-aware, cooldown on failure, per-key stats |
| otp | first regex match | scored ranking (keyword + brand + length) |
| UI | flat keyboard | dashboard, paginated panels/claims, settings, search, csv export |
| CLI | none | full CLI, headless run, doctor |
| health | status json | `/health` `/metrics` `/stats` |

## solver: no keys needed

The engine ships its own Turnstile solver — real Chromium via Playwright.
`SOLVER_MODE=auto` tries the browser first and only falls back to an external
key if the browser is blocked (datacenter IPs sometimes are). `local` uses the
browser only. The bot shows the honest status on the main screen and in
`🔑 keys`: `browser ready` or `browser blocked` + reason.

Install the browser once:

```bash
pip install playwright
playwright install chromium
```

On Railway use the included `Dockerfile` (it installs Chromium) or set
`CHROME_PATH` to a system chromium.

## deploy (Railway)

1. New project → Deploy from repo (or `railway up`).
2. Add a **Volume**, mount at `/data`.
3. Variables (copy from `env.example.txt`):

```
TELEGRAM_BOT_TOKEN=...
OWNER_ID=...
SOLVER_MODE=auto
SOLVERCF_KEYS=            # optional fallback only
DATA_DIR=/data
PORT=8080
```

4. Deploy. Logs should show `Sable Claim Engine v2 | ...`.

`railway.json` already sets `python main.py`, restart-on-failure and a
`/health` check.

## local

```bash
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN=...
export DATA_DIR=./data
python main.py                 # bot
python main.py doctor          # env + network + balance check
python main.py run --once      # single headless pass
python main.py panels add https://xxx.firebaseio.com/
python main.py stats
python main.py export --out claims.csv
```

## bot usage

- `/start` — dashboard
- send any 10-digit number — turnstile → OTP → claim
- `/auto 9876543210` — find the number inside a panel and claim fully auto
- `/check 9876543210` — same as sending the number
- send a firebase URL (or paste a whole message with URLs) — auto-extract,
  auto-add, then a **real check**: devices / online / fresh / numbers, no guesses
- `📋 panels` — add / delete / paginate / 🔍 check
- `🔑 keys` — add, remove, refresh balances
- `🎟 claims` — paginate, search, export txt/csv
- `⚙️ settings` — workers (1-500), otp wait, device age, round delay, retry ttl
- `📈 stats` — live counters + db breakdown

## notes

- `attempts` table means a failed number is not burned twice inside
  `RETRY_TTL_MIN` (default 360m). `claimed` / `registered` are terminal.
- one device stops after its first successful claim.
- a panel with 3 empty rounds goes on a 10 minute cooldown.
- `DATA_DIR` must be the Railway volume mount or data dies on redeploy.
