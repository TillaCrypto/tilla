# TILLA Starter

Everything TILLA offers, and how to use each part. This folder takes you from a key to live data in five minutes.

| File | What it is |
|---|---|
| `tilla_dashboard.py` | A live terminal dashboard. It can also keep a local copy of your data up to date. |
| `.env` | Where your key and your watchlist go. |
| `dashboard.jpg` | What the dashboard looks like. |

You need Python 3.8 or newer, on Windows, macOS or Linux. Nothing to install: the dashboard uses the standard
library only.


## What TILLA holds

**133,616 datapoints on one UTC clock, from 1-minute bars to quarterly, since November 2020** (a market or series
born later starts on its own first bar):

- **12,927 US stocks and ETFs** - open, high, low, close, volume, trade count and VWAP. 2,324 of them at 1 minute and
  hourly, every one of them daily.
- **524 coins** - the same bar plus quote volume and taker buy volume. 150 at 1 minute and hourly, all 524 daily.
- **78 coin futures** - open interest, long/short ratios, taker ratios (5 minutes), funding at each settlement, and the
  premium index (hourly).
- **68 FX pairs** with spreads and tick volume, indices, commodities, the US Treasury curve, SOFR and the Fed,
  BLS, BEA, EIA, Census and CFTC data, DeFi and stablecoins.
- **Every Bitcoin and Ether spot ETF, fund by fund** - daily flows, totals and assets.
- **406 datapoints from our own Bitcoin node** - blocks, fees, sizes, transaction types and miners, 10 minutes to
  quarterly.

Every value is the source's own number. A closed market carries its last real price as a flat no-trade bar; a value
a source never published stays empty - nothing is guessed. Every bar is labelled by its close, in UTC: the 14:00 bar
covers 13:59 to 14:00 on the 1-minute lane, 13:00 to 14:00 on the hourly lane. The full list of every datapoint, with
its first bar: https://tillacrypto.com/inventory.md


## Plans

Every plan holds every datapoint. The plan decides how far back you can read.

| Plan | Price | History | Requests | Also |
|---|---|---|---|---|
| Free | $0, no card | the last 30 days | 100 a minute, 10,000 a day | the live tick, resume, corrections, 5 TILLA Scans a day |
| Builder | $49 / month | 1.2 years | 120 a minute, 200,000 a day | everything in Free, unlimited TILLA Scan |
| Pro | $199 / month | 3 years | 300 a minute, 2,000,000 a day | monthly download files, bulk export, commercial use |
| Max | $349 / month | 6 years - every bar since 2020-11-27 | no limit | everything in Pro |

Upgrade or manage your plan at https://tillacrypto.com (Data API).


## Start

1. Get a free key at **https://tillacrypto.com**: Data API, then Get a free key. No card. Keys start with `tk_live_`.
2. Open `.env` and paste the key after `TILLA_API_KEY=`.
3. Run it:

```
python tilla_dashboard.py
```

A new box prints at every minute close. It shows each lane your key holds (Raw, Node), your watchlist of markets
(Markets), how full each one is, what changed, and how many seconds after the close the data arrived. With no key
it runs in demo mode so you can see the layout.


## Your watchlist

Coins and US stocks / ETFs come one bar per market per minute. Name yours in `.env` (up to 200 of each):

```
TILLA_COINS=btc,eth,sol,xrp,doge
TILLA_STOCKS=SPY,QQQ,AAPL,NVDA,MSFT,TSLA
```

Those are the defaults. A coin is its ticker (`btc`) or its pair (`BTCUSDT`). Outside US market hours the stocks
row reads "market closed". The dashboard asks each list at most four times a minute and stops the moment every
market is in, so it runs all day inside a Free key's 10,000 requests.


## Download everything, then tick with TILLA (`tilla.py`)

One file, the standard library only. It reads your key from `.env`.

```
python tilla.py plan                                                          your plan and its history
python tilla.py download --format sqlite --days 2026-11-23..2026-11-29 --out data   EVERYTHING of those days
python tilla.py download --format sqlite --start 2026-11-01 --out data         from a day to today
python tilla.py download --format parquet --days 2026-11-23..2026-11-29 --out data   the same as Parquet
python tilla.py download --format csv --days 2026-11-23..2026-11-29 --out data       the same as CSV
python tilla.py download --format sqlite --only crypto --days ... --out data          one part: crypto | stocks | fx | macro | node
python tilla.py download --format parquet --out data                           Pro / Max: every monthly file you hold
python tilla.py download --format sqlite --markets AAPL,MSFT --days ... --out data   chosen symbols only
python tilla.py follow --out data                                              resume to now, then a line every minute
python tilla.py search btc                                                     find any series or symbol
python tilla.py coverage --series eurusd_close                                 first and newest bar
```

- **Where it lands - one file per cadence, like TILLA's own stores.** SQLite: `data\1min.db`, `5min.db`, `10min.db`,
  `30min.db`, `hour.db`, `daily.db`, `weekly.db`, `monthly.db`, `quarterly.db`. Each holds every table of its cadence:
  `raw_<cadence>` (every named series: FX, macro, rates, crypto, ETF flows ...), `node_<cadence>` (our Bitcoin node),
  `stocks_<cadence>`, `coins_<cadence>`, `futures_5min`, `funding_hour`, `premium_hour` (one row per symbol per bar).
  `--layout one` puts everything in `data\tilla.db`. CSV / Parquet: `data\<cadence>\<table>.csv | .parquet`.
- **A date range is everything:** every named series, the node, and every stock / ETF, coin and future (200 symbols a
  call; 1-minute and hourly bars for the 2,324 stocks & ETFs and 150 coins TILLA keeps at those cadences, daily bars
  for all 12,927 and 524). Measured: one day of everything for Max, SQLite, 0.88 GB in 31 s. If your plan's daily row
  limit is reached it stops cleanly; run the same command again later and it carries on.
- **Pro and Max with no range** download the ready monthly files: every table and every cadence, as Parquet, gzip CSV
  or SQLite. A broken download carries on where it stopped, and every file's size is checked.
- **`follow`** fills everything since your newest bar INTO THE SAME FILES, then stores every closed bar and prints how
  many seconds after the bar's close it reached you (every tick's timing is kept in `data\follow.db`). Every 10
  minutes it applies the values TILLA corrected. Ctrl-C stops it; run it again and it carries on.
- Every time is UTC, and a bar labelled T covers (T-1, T].
- The same calls from your own code:

```python
from tilla import Tilla
t = Tilla()                                   # the key from .env
t.search("btc")["symbols"][:3]
t.bars("AAPL,MSFT", lane="daily", start="2026-11-01")
t.window("eurusd_close,ust_10y", lane="daily", start="2026-01-01")
t.tick()                                      # everything that just closed
```

## Keep your own copy

```
python tilla_dashboard.py --keep tilla.db
```

This one command keeps `tilla.db` (SQLite) complete and correct for as long as it runs:

- **Resume.** It fills in everything since the file last stopped - every lane and your watchlist. A new file
  starts one hour back.
- **Tick.** It adds each new bar as it lands.
- **Heal.** Every 10 minutes it fetches the values we corrected (`/changes`) and applies them, so a fix at the
  source reaches your file too.

Stop it whenever you like. Start it again with the same file and it carries on from where it was.

Reading it with pandas:

```python
import sqlite3, pandas as pd

con = sqlite3.connect("tilla.db")
raw = pd.read_sql("SELECT * FROM bars WHERE layer = 'raw' AND lane = '1min'", con)
coins = pd.read_sql("SELECT * FROM bars WHERE layer = 'coins'", con)       # series like BTCUSDT_close
wide = raw.pivot_table(index="bar", columns="series", values="value")
```

`bars` holds one row per value: layer (`raw`, `node`, `coins`, `stocks`), lane, bar, series, value.


## The API

Base URL `https://api.tillacrypto.com`. Send your key as the header `X-API-Key`. `<plan>` in a path is yours: `free`,
`builder`, `pro` or `max`. Times are UTC; a bar is labelled by its close. Answers are JSON by default; add
`format=csv`, `ndjson` or `parquet` for files.

Try one:

```
curl -H "X-API-Key: YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/1min?markets=btc,eth&kind=coins&limit=2"
```

**The four calls that keep a copy right:**

```
GET /v1/<plan>/tick?wait=45                              the bar that just closed, every named series you hold
GET /v1/<plan>/bars/1min?markets=btc,eth&kind=coins      market bars: stocks / ETFs, coins, futures, funding
GET /v1/<plan>/resume/<layer>/<lane>?since=2026-11-01    everything on a lane since a time (csv, ndjson, parquet)
GET /v1/<plan>/changes?since=2026-11-01                  every value corrected since a time
```

**Every call:**

| Call | Returns |
|---|---|
| `/v1/<plan>/bars/<lane>?markets=AAPL,MSFT&kind=stocks` | stocks / ETFs and coins at 1min, hour, daily; coin futures at 5min (`kind=futures`); funding and premium hourly (`kind=funding`, `kind=premium`) |
| `/v1/<plan>/raw/<lane>?series=eurusd_close,ust_10y` | named series (FX, indices, commodities, rates, macro, ETF flows, on-chain), paged with `next_start` |
| `/v1/<plan>/node/<lane>?series=...` | our own Bitcoin node, 10min to quarterly |
| `/v1/<plan>/market/<id>` | one whole market in one call (btc with its ETFs and miners, nvda, eurusd, gold) |
| `/v1/<plan>/tick` | everything your key holds for the bar that just closed |
| `/v1/<plan>/resume/<layer>/<lane>?since=...` | every bar since a time, streamed |
| `/v1/<plan>/changes?since=...` | every value corrected since a time, with its new value |
| `/v1/<plan>/files` | the whole set as monthly download files - Parquet, CSV or SQLite (Pro and up) |
| `/v1/<plan>/export/<layer>/<lane>?format=csv` | a whole window as one file (Pro and up) |
| `/v1/inventory` | every lane and named series your key holds - the exact names to ask for |
| `/v1/markets` | every market, its id and its related markets (no key) |
| `/v1/usage` | your plan, limits and what you have used today |
| `/v1/status` | the newest bar and whether the feed is live (no key) |
| `/v1/samples` | the free sample, no key: one whole day of every table, and one tick |
| `/v1` | the full list of calls; https://api.tillacrypto.com/openapi.json has every parameter |

**Lanes:** `1min`, `5min`, `10min` (node), `30min`, `hour`, `daily`, `weekly`, `monthly`, `quarterly`.
**Ranges:** `start` and `end` as `YYYY-MM-DD` or `YYYY-MM-DD HH:MM` (UTC, both ends included), or `period=7d`, `30d`,
`6m`, `1y`, `all`. With no start you get the newest bars. When an answer says `more: true`, ask again with
`start=` the `next_start` it gave you.
**Names:** a named series is `<market>_<field>` (`btc_funding`, `eurusd_close`, `ust_10y`); a pattern works too
(`eurusd_*`). `/v1/inventory` lists every name your key holds - use those, never a guess.


## TILLA Scan - check any data set, free

Open https://tillacrypto.com/#scan and drop in a file: CSV, TSV, JSON of any shape, Parquet, SQLite (every table),
or a .gz of them. It runs in your browser; the file is never uploaded. Each finding is a FAULT (wrong in any data
set) or a LOOK (often a fault, sometimes real), with the column, the count and an example. It checks:

- **Time:** missing steps, duplicate times, rows out of order, times in the future, dates that cannot be read, two
  time formats or time zones in one column.
- **Values:** frozen values, spikes that snap back, a unit that changes (x10 / x100 / x1000), placeholders (-999,
  9999), negative quantities, percent over 100, impossible ages, temperatures, coordinates and scores.
- **Markets:** impossible OHLC bars, negative or zero prices, ask below bid, frozen bars, copied rows.
- **Text and structure:** rows with too many or too few cells, repeated or empty column names, text in number
  columns, numbers written as $1,234 or 12k, N/A and #VALUE!, stray spaces, broken encoding, one value spelled many
  ways, yes/no written several ways, invalid emails, empty and constant columns.
- **Keys and totals:** repeated rows and ids, repeated SKUs or emails, totals that are not quantity x price, keys
  that point to a row that does not exist in another table.

Download the report as CSV, JSON, or a plain summary to hand to a person or an AI. Every check explained:
https://tillacrypto.com/#d-scan


## Using an AI agent (Claude, ChatGPT, Cursor and others)

Add this address as a custom connector (in Claude.ai: Settings -> Connectors -> Add custom connector):

```
https://mcp.tillacrypto.com/mcp?key=YOUR_KEY
```

with the same key as your `.env`. Then just ask: *"BTC price against spot ETF flows this month"*, *"NVDA and BTC on
one hourly chart"*, *"scan this CSV for problems"*.

- **No key yet?** Add `https://mcp.tillacrypto.com/mcp` without one. Your AI calls the `tilla_free_key` tool, gets a
  free key on the spot (no account) and uses it.
- **22 tools:** the latest bar, a range of bars, one whole market, the live tick, corrections, search, coverage, an
  export link, your plan and usage, the plans, every market, the docs, a free key, and TILLA Scan for any data your AI
  pastes or links: `tilla_scan` -> `tilla_scan_findings` -> `tilla_scan_validate` -> `tilla_scan_compare`.
- **Local instead** (Claude Desktop, Claude Code, Cursor): `pip install tilla-mcp`, then set `TILLA_API_KEY` to your
  key. Guide: https://tillacrypto.com/#d-g-mcp


## Errors

| Code | Meaning | Fix |
|---|---|---|
| 400 | a parameter is wrong | the message names it |
| 401 | missing or invalid key | check `X-API-Key`, or the key in `.env` |
| 403 | your plan does not hold that lane, series or date | `/v1/inventory` and `/v1/usage` show what you hold |
| 404 | no such call or market | `/v1` lists every call |
| 413 | too much in one request | fewer series, or page with `next_start` |
| 429 | over your rate limit | wait the seconds in `Retry-After` |
| 503 | a short maintenance window | retry in a few seconds; the dashboard does this for you |


## Free sample, no key

One whole UTC day of every table (SQLite) and one tick of every datapoint (CSV): https://tillacrypto.com/#d-samples


Questions: support@tillacrypto.com - I answer every message myself.
