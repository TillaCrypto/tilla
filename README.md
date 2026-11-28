<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/tilla-logo-white.png">
    <img src="assets/tilla-logo.png" alt="TILLA" width="120">
  </picture>
</p>

# TILLA

Market data on **one UTC clock**: US stocks and ETFs, coins, coin futures, FX, rates and macro, from 1-minute bars to
quarterly, since November 2020.

- **133,784 datapoints** (133,378 raw + 406 from our own Bitcoin node): 12,951 US stocks and ETFs, 524 coins, 78 coin
  futures (open interest, funding, long/short), 68 FX pairs, indices, commodities, rates and macro.
- **Every market on the same timestamp.** BTC, NVDA, EUR/USD and the 10-year yield line up bar for bar.
- **Bitcoin and Ether spot ETF flows, fund by fund**, daily.
- **Every value is the source's own number.** A value a source never published stays empty - nothing is guessed.
- **Every plan holds every datapoint**; plans differ only by how far back you can read.

Site: https://tillacrypto.com · Docs: https://tillacrypto.com/#docs · Plans: https://tillacrypto.com/#pricing

## Start in three steps

**1. Get a free key** (no card): https://tillacrypto.com -> Data API -> Get a free key.

**2. Run the starter package** - a live terminal dashboard that also keeps a local copy of your data up to date:

```
cd starter
python tilla_dashboard.py
```

Put your key in `starter/.env` first. Python 3.8+, standard library only. Everything it can do, and every call, is in
[`starter/README.md`](starter/README.md). The same files download as https://tillacrypto.com/starter.zip.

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
| Builder | $49 / month | 1.2 years | 120 a minute |
| Pro | $199 / month | 2 years, plus monthly download files | 300 a minute |
| Max | $349 / month | everything since 2020-11-27 | no limit |

## What's in here

| Folder | What it is |
|---|---|
| [`starter/`](starter) | the starter package: the dashboard, a `.env` for your key and watchlist, and the full README |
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
