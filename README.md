<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/tilla-logo-white.png">
    <img src="assets/tilla-logo.png" alt="TILLA" width="120">
  </picture>
</p>

# TILLA

Aligned market data for quants and AI: crypto, stocks, FX and macro on **one UTC clock**, from 1-minute bars to
quarterly.

- **133,784 datapoints** (133,378 raw + 406 from our own Bitcoin node): 12,951 US stocks and ETFs, 524 coins, 78 coin
  futures with open interest, funding and long/short, 68 FX pairs, indices, commodities, rates and macro.
- **Every market lines up.** BTC, NVDA, EUR/USD, the 10-year yield and gold share the same timestamp. No joins, no drift.
- **Bitcoin and Ether spot ETF flows, fund by fund**, daily, next to price, funding and open interest.
- **Our own Bitcoin node**: block-by-block fees, sizes, transaction types and miners on the same clock as the market.
- **Your copy never breaks.** Go offline and one call refills every missed bar; a second call delivers every value a
  source corrected later.
- **Every value is the source's own.** A value a source never published stays empty and named - nothing is guessed.
- **Every plan holds every datapoint**; plans differ by how far back you reach.

Site: https://tillacrypto.com · Docs: https://tillacrypto.com/#docs · Plans: https://tillacrypto.com/#pricing ·
Free data checker: [TILLA Scan](https://tillacrypto.com/#verity) (runs in your browser - the file is never uploaded)

## A key and a first call

A free key, no card - sign up at https://tillacrypto.com, or with no account at all:

```
curl -X POST https://api.tillacrypto.com/v1/demo_key
```

Bitcoin and Ether, the last 1-minute bars:

```
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/1min?markets=btc,eth&kind=coins&limit=10"
```

NVDA and AAPL, hourly:

```
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/bars/hour?markets=NVDA,AAPL&kind=stocks&limit=10"
```

Every Bitcoin spot ETF fund, daily flows:

```
curl -H "X-API-Key: tk_live_YOUR_KEY" "https://api.tillacrypto.com/v1/free/raw/daily?series=btc_etf_ibit,btc_etf_fbtc,btc_etf_flow&period=14d"
```

Every bar is labelled by its close, in UTC. JSON, CSV, NDJSON or Parquet (`format=`). Every route:
https://api.tillacrypto.com/openapi.json · A [Postman collection](postman) has the calls ready to run.

| Route | What it gives |
|---|---|
| `GET /v1/<tier>/bars/<lane>?markets=...&kind=stocks\|coins\|futures\|funding\|premium` | per-market bars: stocks / ETFs and coins (1min, hour, daily), coin futures (5min), funding and premium (hour) |
| `GET /v1/<tier>/raw/<lane>?series=...` | named series: FX, indices, commodities, rates, macro, ETF flows, on-chain - 1min to quarterly |
| `GET /v1/<tier>/node/<lane>?series=...` | our own Bitcoin node, 10min to quarterly |
| `GET /v1/latest?series=...` | the newest value of any series |
| `GET /v1/<tier>/resume/<layer>/<lane>?since=...` | every bar since you stopped, streamed |
| `GET /v1/<tier>/changes?since=...` | every value a source corrected since a time |

## In your AI agent (MCP)

```
pip install tilla-mcp
```

```jsonc
{
  "mcpServers": {
    "tilla": {
      "command": "tilla-mcp",
      "env": { "TILLA_API_KEY": "tk_live_your_key_here" }
    }
  }
}
```

With [uv](https://docs.astral.sh/uv/) there is nothing to install: `"command": "uvx", "args": ["tilla-mcp"]`.

**Or nothing to install at all - the hosted server:** `https://mcp.tillacrypto.com/mcp` (streamable HTTP). Send your
key as the `X-API-Key` header (or `Authorization: Bearer <key>`); the free tools answer without one.

```json
{ "mcpServers": { "tilla": { "url": "https://mcp.tillacrypto.com/mcp", "headers": { "X-API-Key": "tk_live_..." } } } }
```

14 read-only tools for Claude, Cursor or any MCP client: latest values, history, one whole market at a time, the live
tick, corrections and plans. Ask things like *"BTC price against spot ETF flows this month"* or *"NVDA and BTC on one
hourly chart"*. Tool list: [`mcp/README.md`](mcp/README.md).

<a href="https://glama.ai/mcp/servers/TillaCrypto/tilla"><img width="380" src="https://glama.ai/mcp/servers/TillaCrypto/tilla/badge" alt="TILLA MCP server on Glama" /></a>

## What's in here

| Folder | What it is |
|---|---|
| [`starter/`](starter) | the starter package: `tilla_dashboard.py`, a live terminal dashboard with a watchlist of stocks and coins that keeps a SQLite copy current - **resume** what you missed, **tick** every new bar, **heal** what a source corrected. Standard library only. The same files as https://tillacrypto.com/starter.zip |
| [`mcp/`](mcp) | `tilla_mcp.py`: the MCP server (also `pip install tilla-mcp`) |
| [`examples/`](examples) | a first call, coins and stocks side by side, a day of data in pandas, `langchain_tools.py` (TILLA as LangChain tools), `n8n_tilla_workflow.json` (import into n8n), `recover_missed_bars.py` |
| [`postman/`](postman) | the API as a Postman collection; Insomnia and other clients import `https://api.tillacrypto.com/openapi.json` |

```
cd starter
python tilla_dashboard.py
```

## Safe to run

Everything here only reads market data from `api.tillacrypto.com` over HTTPS. Nothing trades, touches a wallet or
reads your other files. Your key stays in your own `.env` or environment and goes only to the TILLA API.

## License

The code is MIT ([LICENSE](LICENSE)). The data you pull with it is covered by your TILLA plan:
https://tillacrypto.com/#d-license

## Contact

I answer every message myself: support@tillacrypto.com, [@TillaCryptoHub](https://x.com/TillaCryptoHub) on X, or an
issue on this repo.
