# TILLA Starter

Everything TILLA offers, and how to use each part. This folder takes you from a key to live data in five minutes.

| File | What it is |
|---|---|
| `tilla.py` | The one engine: `download` (any format, any days or months), `follow` (resume to now, then a live box every minute while every bar lands in your files), `search`, `coverage`, `plan`. |
| `.env` | Where your key goes. |
| `dashboard.jpg` | What the live box looks like. |

You need Python 3.8 or newer, on Windows, macOS or Linux. Nothing to install: `tilla.py` uses the standard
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
3. Download history, then keep it live:

```
python tilla.py download --format sqlite --days 2026-11-23..2026-11-29 --out data
python tilla.py follow --out data
```

`follow` first resumes your files to now and prints how long that took. Then a box prints at every minute close:
every lane you are owed at that minute (Raw, Node), filled / owed, new, same, closed, notes, and how many seconds
after the bar's close it reached you. TILLA's base starts each tick 4 seconds after the close and writes it about half
a second later, so about 4.5 s is the speed of the source itself. With no key, `python tilla.py dashboard` shows the
box on the clock, marked DEMO.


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
python tilla.py follow --out data                                              resume to now, then a box every minute
python tilla.py follow --format parquet --out data                             the same for Parquet (or csv) files
python tilla.py follow --once --out data                                       resume to now and stop
python tilla.py search btc                                                     find any series or symbol
python tilla.py coverage --series eurusd_close                                 first and newest bar
```

- **Where it lands.**
  - **SQLite - one file per cadence, like TILLA's own stores:** `data\1min.db`, `5min.db`, `10min.db`, `30min.db`,
    `hour.db`, `daily.db`, `weekly.db`, `monthly.db`, `quarterly.db`. Each holds every table of its cadence:
    `raw_<cadence>` (every named series: FX, macro, rates, crypto, ETF flows ...), `node_<cadence>` (our Bitcoin
    node), `stocks_<cadence>`, `coins_<cadence>`, `futures_5min`, `funding_hour`, `premium_hour` (one row per symbol
    per bar). `--layout one` puts everything in `data\tilla.db`.
  - **Parquet / CSV - one whole file per table per period, the layout DuckDB, pandas, Polars and Spark read as one
    dataset:** `data\<cadence>\<table>\<period>.parquet` (or `.csv.gz`). Tables: `raw`, `node`, `stocks`, `coins`,
    `futures`, `funding`, `premium`. Period: the UTC day on 1min / 5min / 10min / 30min / hour
    (`data\1min\stocks\2026-11-30.parquet`), the month on daily (`data\daily\stocks\2026-11.parquet`), the year on
    weekly / monthly / quarterly. A bar is in the period its close falls in (the 00:00 bar closes the day before).
    Every file is whole - never pages, never appended.
- **A date range is everything:** every named series, the node, and every stock / ETF, coin and future (1-minute and
  hourly bars for the 2,324 stocks & ETFs and 150 coins TILLA keeps at those cadences, daily bars for all 12,927 and
  524). Measured 2026-12-01 through the public URL, four plans downloading at once: a week of everything (3.5 million
  rows) in 70 s as SQLite, 82 s as Parquet, 67-110 s as CSV. Free's 5 million rows a day hold one format of a week. If your
  plan's daily row limit is reached it stops cleanly; run the same command again later and it carries on - a file
  already whole is never asked again.
- **Pro and Max with no range** download the whole history as TILLA's ready monthly files, into
  `data\archive\<cadence>\<YYYY-MM>\<name>.parquet` (or `.csv.gz` / `.db`): one file per name - stocks, coins,
  futures, funding, premium, fx, crypto, macro, global, node, blocks - per cadence per month. A broken download
  carries on where it stopped, and every file's size is checked. For the newest days and live ticking, add a
  `--days` download and `follow` beside it.
- **`follow`** fills everything since your newest bar INTO THE SAME FILES - every named series, the node, and every
  stock, ETF, coin and future - and prints how long the resume took. Then it draws the box at every minute close.
  - SQLite: every closed bar of the named lanes is written the minute it lands; the stock, coin and futures tables
    come every 5 minutes (minute and 5-minute bars), each hour (hourly bars) and at 03:02 UTC (day bars); every value
    TILLA corrects reaches your file within 10 minutes. Each tick's timing is kept in
    `data\follow.db`.
  - Parquet / CSV: the box ticks every minute; at two minutes past each hour today's files are written again, whole,
    and a period that has become final is written its last time (final: a day 3 minutes after it closes, our node two
    bars later, daily and slower two days after - late printers). A final file is never touched again. What each
    file holds and when it was taken is kept in `data\.tilla_files.json`.
  - Ctrl-C stops it; run it again and it carries on from the newest bar.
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

## Reading your files

```python
import sqlite3, pandas as pd

con = sqlite3.connect("data/1min.db")
raw = pd.read_sql('SELECT * FROM "raw_1min" ORDER BY timestamp', con)          # every named series, one row a bar
btc = pd.read_sql("SELECT * FROM coins_1min WHERE sym = 'BTCUSDT'", con)      # one row per symbol per bar
aapl = pd.read_sql("SELECT * FROM stocks_1min WHERE sym = 'AAPL'", con)

import duckdb                                                                 # Parquet / CSV: a table is its folder
stocks = duckdb.sql("SELECT * FROM 'data/1min/stocks/*.parquet' WHERE sym = 'NVDA'").df()
day = pd.read_parquet("data/1min/stocks/2026-11-30.parquet")                  # or one day
fx = pd.read_csv("data/hour/raw/2026-11-30.csv.gz")                           # CSV: the same, gzip-compressed
```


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
