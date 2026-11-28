# TILLA Starter

Crypto, US stocks and ETFs, FX, indices, rates and macro on one 1-minute clock, plus chain data from our own
Bitcoin node. 133,784 datapoints: 133,378 raw and 406 from our node - 12,951 US stocks and ETFs, 524 coins,
78 coin futures, 68 FX pairs and the macro, every value the source's own. Every plan holds all of it; the plan
decides how far back you can read (Free 30 days, Builder 1.2 years, Pro 2 years, Max the whole set from 2020-11-27).

This folder takes you from a key to live data in five minutes.

| File | What it is |
|---|---|
| `tilla_dashboard.py` | A live terminal dashboard. It can also keep a local copy of your data up to date. |
| `.env` | Where your key and your watchlist go. |
| `dashboard.jpg` | What the dashboard looks like. |

You need Python 3.8 or newer, on Windows, macOS or Linux. Nothing to install: the dashboard uses the standard
library only.


## Start

1. Get a free key at **https://tillacrypto.com**: Data API, then Get a free key. No card.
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


## The API in four calls

Base URL `https://api.tillacrypto.com`. Send your key as the header `X-API-Key`. `<tier>` is your plan: free,
builder, pro, max or enterprise. Times are UTC; a bar is labelled by its close.

```
GET /v1/<tier>/tick?wait=45                              the bar that just closed, every named series you hold
GET /v1/<tier>/bars/1min?markets=btc,eth&kind=coins      market bars: stocks / ETFs, coins, futures, funding
GET /v1/<tier>/resume/<layer>/<lane>?since=2026-11-01    everything on a lane since a time (csv, ndjson, parquet)
GET /v1/<tier>/changes?since=2026-11-01                  every value corrected since a time
```

Try one:

```
curl -H "X-API-Key: YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/1min?markets=btc,eth&kind=coins&limit=2"
```

More calls:

| Call | Returns |
|---|---|
| `/v1/<tier>/raw/<lane>?series=eurusd_close,ust_10y` | named raw series (FX, macro, rates, ETF flows ...), paged with `next_start` |
| `/v1/<tier>/bars/<lane>?markets=AAPL,MSFT` | stocks / ETFs and coins at 1min, hour, daily; coin futures at 5min; funding and premium hourly |
| `/v1/<tier>/node/<lane>` | our own Bitcoin node (every plan) |
| `/v1/<tier>/files` | the whole set as ready download files - Parquet, CSV or SQLite (Pro and up) |
| `/v1/<tier>/export/<layer>/<lane>?format=csv` | a whole window as one file (Pro and up) |
| `/v1/inventory` | every lane and named series your key holds |
| `/v1/usage` | your limits and what you have used today |
| `/v1/samples` | the free sample, no key: one whole day of every table |
| `/v1` | the full list of calls |

Layers are `raw` (from 2020-11-27) and `node`, to now. `/v1/inventory` lists the lanes each one holds for your key.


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


## Using an AI agent?

Point Claude, Cursor or any MCP client at `https://mcp.tillacrypto.com/mcp` with your key, or run it locally with
`pip install tilla-mcp`. The AI agents guide is in the docs at https://tillacrypto.com (Docs, Guides).


Questions: support@tillacrypto.com
