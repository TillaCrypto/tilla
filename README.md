<p align="center">
  <img src="assets/tilla-round-400.png" alt="TILLA" width="128">
</p>

<h1 align="center">TILLA</h1>

<p align="center">
  <b>Aligned market data for quants and AI: crypto, stocks, FX and macro on one clock.</b><br>
  133,616 datapoints · 1-minute to quarterly · every bar since November 27, 2020 · each new bar about 5 s after it closes
</p>

<p align="center">
  <a href="https://api.tillacrypto.com/v1/status"><img alt="API status" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fapi.tillacrypto.com%2Fv1%2Fstatus&query=%24.latest_row&label=newest%20bar%20(UTC)&color=10b981&style=flat-square"></a>
  <a href="https://pypi.org/project/tilla-mcp/"><img alt="PyPI" src="https://img.shields.io/pypi/v/tilla-mcp?label=tilla-mcp&color=10b981&style=flat-square"></a>
  <a href="#for-ai-agents-mcp"><img alt="MCP" src="https://img.shields.io/badge/MCP-22%20tools-10b981?style=flat-square"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.8%2B-0f172a?style=flat-square">
  <img alt="Formats" src="https://img.shields.io/badge/formats-SQLite%20%C2%B7%20Parquet%20%C2%B7%20CSV%20%C2%B7%20JSON-0f172a?style=flat-square">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-0f172a?style=flat-square"></a>
</p>

<p align="center">
  <a href="https://tillacrypto.com"><b>Website</b></a> ·
  <a href="https://tillacrypto.com/#docs"><b>Docs</b></a> ·
  <a href="https://tillacrypto.com/#pricing"><b>Plans</b></a> ·
  <a href="https://tillacrypto.com/#scan"><b>TILLA Scan</b></a> ·
  <a href="https://tillacrypto.com/inventory.md"><b>Every datapoint</b></a>
</p>

---

## What you get

<table>
<tr>
<td width="33%" valign="top"><b>One clock</b><br>BTC, NVDA, EUR/USD and the 10-year yield line up bar for bar, every bar labelled by its close in UTC.</td>
<td width="33%" valign="top"><b>Every market</b><br>12,927 US stocks and ETFs, 524 coins, 78 coin futures, 68 FX pairs, indices, commodities, rates and macro.</td>
<td width="33%" valign="top"><b>Six years deep, live in seconds</b><br>Every bar since 2020-11-27, from 1-minute bars to quarterly; each new bar lands about five seconds after it closes.</td>
</tr>
<tr>
<td valign="top"><b>Spot ETF flows, fund by fund</b><br>All 23 Bitcoin and Ether spot ETFs, each since it launched: daily flows, totals and assets.</td>
<td valign="top"><b>Our own Bitcoin node</b><br>406 datapoints: blocks, fees, sizes, transaction types and miners.</td>
<td valign="top"><b>Nothing guessed</b><br>Every value is the source's own number. A missed bar is refilled from the source's history, never copied forward; every correction is published with what it was and what it is now.</td>
</tr>
<tr>
<td valign="top"><b>Coin futures</b><br>78 of them: open interest, funding, long/short and the premium index, on the same clock as spot.</td>
<td valign="top"><b>Rates and macro</b><br>The Treasury curve, SOFR, the Fed, BLS, BEA, EIA and Census, next to every market.</td>
<td valign="top"><b>TILLA Scan</b><br>Check any file before you trust it: 96 of 96 planted faults caught, zero false alarms, 100 million cells in under two minutes.</td>
</tr>
<tr>
<td valign="top"><b>Built for AI</b><br>A hosted MCP server with 22 tools, on the official MCP registry: Claude, ChatGPT or Cursor pull the market themselves.</td>
<td valign="top"><b>However you build</b><br>REST API, a Python client, and downloads in SQLite, Parquet or CSV.</td>
<td valign="top"><b>Start free</b><br>A free key in one call, no card. Every plan holds every datapoint.</td>
</tr>
</table>

Every plan holds every datapoint; plans differ by how far back you can read, request limits and download files.

---

## Start in three steps

**1. Get a free key** (no card) at https://tillacrypto.com: Data API, then Get a free key.

**2. Download a week and keep it live** with the starter package (Python 3.8+, standard library only). Put your key in
`starter/.env`, then:

```bash
cd starter
python tilla.py download --format sqlite --days 2026-11-23..2026-11-29 --out data   # a week of everything
python tilla.py follow --out data                                                   # up to now, then every minute
```

<p align="center"><img src="starter/dashboard.jpg" alt="The live box" width="720"></p>

Files land like TILLA's own stores: one SQLite file per cadence (`data/1min.db`, `hour.db`, `daily.db` ...), or Parquet
and CSV in the layout DuckDB, pandas and Polars read as one dataset. Every command:
[`starter/README.md`](starter/README.md). The same files download as https://tillacrypto.com/starter.zip.

**3. Or call the API directly:**

```bash
# the last 10 minutes of BTC and ETH
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/1min?markets=btc,eth&kind=coins&limit=20"

# NVDA and AAPL, hourly
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/hour?markets=NVDA,AAPL&kind=stocks&limit=10"

# Bitcoin spot ETF flows, fund by fund, two weeks
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/raw/daily?series=btc_etf_ibit,btc_etf_fbtc,btc_etf_flow&period=14d"
```

```python
import requests, pandas as pd

r = requests.get("https://api.tillacrypto.com/v1/free/market/btc",
                 params={"lane": "hour", "period": "30d"},
                 headers={"X-API-Key": "tk_live_YOUR_KEY"}).json()
df = pd.DataFrame(r["data"], columns=["timestamp"] + r["series"])
```

Answers come as JSON, CSV, NDJSON or Parquet (`format=`). Put your plan where `free` is.

| Call | What it gives |
|---|---|
| `GET /v1/<plan>/bars/<lane>?markets=...&kind=stocks\|coins\|futures\|funding\|premium` | per-market bars: stocks / ETFs and coins (1min, hour, daily), coin futures (5min), funding and premium (hour) |
| `GET /v1/<plan>/raw/<lane>?series=...` | named series: FX, indices, commodities, rates, macro, ETF flows, on-chain - 1min to quarterly |
| `GET /v1/<plan>/node/<lane>?series=...` | our own Bitcoin node, 10min to quarterly |
| `GET /v1/<plan>/market/<id>` | one whole market in one call (btc with its ETFs and miners, nvda, eurusd, gold) |
| `GET /v1/<plan>/tick` | everything your key holds for the bar that just closed, in one call |
| `GET /v1/<plan>/resume/<layer>/<lane>?since=...` | every bar since you stopped, streamed |
| `GET /v1/<plan>/changes?since=...` | every value a source corrected since a time |
| `GET /v1/search?q=...` | the exact name of any series or symbol (no key) |
| `GET /v1/inventory` | every series your key holds |

Every route: https://api.tillacrypto.com/openapi.json · A [Postman collection](postman) has them ready to run.

---

## Plans

| Plan | Price | History | Requests |
|---|---|---|---|
| Free | $0, no card | the last 30 days | 100 a minute |
| TILLA Scan | $10 / month | the last 30 days (Free's data) + unlimited TILLA Scan | 100 a minute |
| Builder | $49 / month | 1.2 years | 120 a minute |
| Pro | $199 / month | 3 years, plus monthly download files | 300 a minute |
| Max | $349 / month | 6 years - every bar since 2020-11-27 | no limit |

Every plan holds all 133,616 datapoints. Builder, Pro and Max include unlimited **TILLA Scan**.

---

## TILLA Scan - check any data file

Drop any CSV, TSV, JSON, Parquet, Excel or SQLite file (or a .gz of them) into https://tillacrypto.com/#scan (it runs in
your browser; the file is never uploaded) and get every fault - missing or duplicate times, frozen values, spikes, unit changes, impossible OHLC
bars, broken text, keys and totals that do not add up - each with its rows, why and what to check, plus a health score.
Several files at once, with their summaries in one zip. On our test bench it caught 96 of 96 planted faults with zero
false alarms on 9 clean files, and it reads 100 million cells in under two minutes on one core. Free: 5 scans a day;
unlimited and any size with the TILLA Scan plan ($10/month) or Builder, Pro, Max.

---

## For AI agents (MCP)

One address for Claude, ChatGPT, Cursor or any MCP client:

```text
https://mcp.tillacrypto.com/mcp
```

or run it locally: `pip install tilla-mcp`. 22 tools: `tilla_free_key` (a key at once, no account), `tilla_inventory`,
`tilla_latest`, `tilla_window`, `tilla_market`, `tilla_tick`, `tilla_search`, `tilla_coverage`, `tilla_export` ... and
TILLA Scan for any data the agent gets: `tilla_scan` -> `tilla_scan_findings` -> `tilla_scan_validate` ->
`tilla_scan_compare`.

---

## What's in here

| Folder | What it is |
|---|---|
| [`starter/`](starter) | the starter package: `tilla.py`, one file (download in any format, follow live, search, coverage) and its README |
| [`examples/`](examples) | a first call, coins and stocks side by side, a day of data in pandas, refilling missed bars, LangChain, Haystack, n8n, a notebook, and our numbers checked against Binance, FRED and mempool.space |
| [`mcp/`](mcp) | the `tilla-mcp` package (the same tools as the hosted server) |
| [`postman/`](postman) | the API as a Postman collection |
| [`plugins/`](plugins), [`.claude-plugin/`](.claude-plugin) | TILLA as a Cursor and a Claude Code plugin |

## Safe to run

Everything here only reads market data from `api.tillacrypto.com` over HTTPS. Nothing trades, touches a wallet or
reads your other files. Your key stays in your own `.env` and goes only to the TILLA API.

## License

The code is MIT ([LICENSE](LICENSE)). The data you pull with it is covered by your TILLA plan:
https://tillacrypto.com/#d-license

## Contact

I answer every message myself: support@tillacrypto.com, [@TillaCryptoHub](https://x.com/TillaCryptoHub) on X, or an
issue on this repo.
