<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/tilla-logo-white.png">
    <img src="assets/tilla-logo.png" alt="TILLA" width="120">
  </picture>
</p>

# TILLA

Market data on **one UTC clock**: US stocks and ETFs, coins, coin futures, FX, rates and macro, from 1-minute bars to
quarterly - **6 years, every bar since November 27, 2020**.

- **133,616 datapoints** (133,210 market + 406 from our own Bitcoin node): 12,927 US stocks and ETFs, 524 coins, 78 coin
  futures (open interest, funding, long/short), 68 FX pairs, indices, commodities, rates and macro.
- **Every market on the same timestamp.** BTC, NVDA, EUR/USD and the 10-year yield line up bar for bar.
- **Bitcoin and Ether spot ETF flows, fund by fund**, daily.
- **Every value is the source's own number.** A value a source never published stays empty - nothing is guessed.
- **Every plan holds every datapoint**; plans differ only by how far back you can read.

Site: https://tillacrypto.com · Docs: https://tillacrypto.com/#docs · Plans: https://tillacrypto.com/#pricing

## Start in three steps

**1. Get a free key** (no card): https://tillacrypto.com -> Data API -> Get a free key.

**2. Download and keep it live with the starter package** (Python 3.8+, standard library only; put your key in
`starter/.env` first):

```
cd starter
python tilla.py download --format sqlite --days 2026-11-23..2026-11-29 --out data   # a week of everything
python tilla.py follow --out data                                                   # resume to now, then a live box every minute
```

![The live box](starter/dashboard.jpg)

The download lands like TILLA's own stores - one file per cadence (`data/1min.db`, `5min.db`, `hour.db`, `daily.db`
...), each holding every table of that cadence: the named series, our node, and every stock, ETF, coin and future.
Parquet and CSV work the same way. Everything it can do is in [`starter/README.md`](starter/README.md); the same files
download as https://tillacrypto.com/starter.zip.

**3. Or call the API directly:**

```
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/1min?markets=btc,eth&kind=coins&limit=10"
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/hour?markets=NVDA,AAPL&kind=stocks&limit=10"
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/raw/daily?series=btc_etf_ibit,btc_etf_fbtc,btc_etf_flow&period=14d"
```

Every bar is labelled by its close, in UTC. Answers come as JSON, CSV, NDJSON or Parquet (`format=`).

| Call | What it gives |
|---|---|
| `GET /v1/<plan>/bars/<lane>?markets=...&kind=stocks\|coins\|futures\|funding\|premium` | per-market bars: stocks / ETFs and coins (1min, hour, daily), coin futures (5min), funding and premium (hour) |
| `GET /v1/<plan>/raw/<lane>?series=...` | named series: FX, indices, commodities, rates, macro, ETF flows, on-chain - 1min to quarterly |
| `GET /v1/<plan>/node/<lane>?series=...` | our own Bitcoin node, 10min to quarterly |
| `GET /v1/<plan>/tick` | everything your key holds for the bar that just closed, in one call |
| `GET /v1/<plan>/resume/<layer>/<lane>?since=...` | every bar since you stopped, streamed |
| `GET /v1/<plan>/changes?since=...` | every value a source corrected since a time |
| `GET /v1/inventory` | every series your key holds |

Every route: https://api.tillacrypto.com/openapi.json · A [Postman collection](postman) has them ready to run.

## Plans

| Plan | Price | History | Requests |
|---|---|---|---|
| Free | $0, no card | the last 30 days | 100 a minute |
| TILLA Scan | $10 / month | the last 30 days (Free's data) + unlimited TILLA Scan | 100 a minute |
| Builder | $49 / month | 1.2 years | 120 a minute |
| Pro | $199 / month | 3 years, plus monthly download files | 300 a minute |
| Max | $349 / month | 6 years - every bar since 2020-11-27 | no limit |

Every plan holds all 133,616 datapoints. Builder, Pro and Max include unlimited **TILLA Scan**.

## TILLA Scan - check any data file

Drop any CSV, TSV, JSON, Parquet or SQLite file into https://tillacrypto.com/#verity (it runs in your browser; the file
is never uploaded) and get every fault - missing or duplicate times, frozen values, spikes, unit changes, impossible
OHLC bars, broken text, keys and totals that do not add up - each with its rows, why and what to check, plus a health
score. Free 5 scans a day; unlimited and any size with the TILLA Scan plan ($10/month) or Builder, Pro, Max.

## For AI agents (MCP)

One address: `https://mcp.tillacrypto.com/mcp` (Claude, ChatGPT, Cursor or any MCP client), or `pip install tilla-mcp`.
22 tools: `tilla_free_key` (a key at once), `tilla_inventory`, `tilla_latest`, `tilla_window`, `tilla_market`,
`tilla_tick`, `tilla_search`, `tilla_coverage`, `tilla_export` ... and TILLA Scan for any data the agent gets:
`tilla_scan` -> `tilla_scan_findings` -> `tilla_scan_validate` -> `tilla_scan_compare`.

## What's in here

| Folder | What it is |
|---|---|
| [`starter/`](starter) | the starter package: `tilla.py`, one file (download in any format, follow live with the box, search, coverage), a `.env` for your key, and the full README |
| [`examples/`](examples) | a first call, coins and stocks side by side, a day of data in pandas, refilling missed bars |
| [`postman/`](postman) | the API as a Postman collection |

## Safe to run

Everything here only reads market data from `api.tillacrypto.com` over HTTPS. Nothing trades, touches a wallet or
reads your other files. Your key stays in your own `.env` and goes only to the TILLA API.

## License

The code is MIT ([LICENSE](LICENSE)). The data you pull with it is covered by your TILLA plan:
https://tillacrypto.com/#d-license

## Contact

I answer every message myself: support@tillacrypto.com, [@TillaCryptoHub](https://x.com/TillaCryptoHub) on X, or an
issue on this repo.
