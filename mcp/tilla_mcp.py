"""
TILLA MCP server — let any AI agent pull the TILLA data set directly.
=====================================================================
Wraps the TILLA data API (https://api.tillacrypto.com, /v1/*) as Model Context
Protocol tools. Once a user adds this server to their agent (Claude Desktop /
Claude Code / Cursor / any MCP client), the agent can query TILLA on its own —
no browser, no copy-paste.

Every tool maps to one route of the API; `TOOL_ROUTES` names it.

What it serves:
  133,616 datapoints - the source's own values and our own Bitcoin node - crypto spot and
  derivatives, US stocks and ETFs, FX, rates and macro - every value on one UTC
  clock. Every plan holds every datapoint; plans differ by history. The plan is in the path.

Auth:
  No key? The tilla_free_key tool returns a free one at once (no account); pass it as api_key to any tool.
  Or set TILLA_API_KEY (local), or connect to https://mcp.tillacrypto.com/mcp?key=tk_live_... (any client).
  tilla_scan (free, no key) checks any data set with TILLA Scan.
  The keyless tools (about, status, tiers, markets, sample, health, docs) work
  without a key.

Config (env):
  TILLA_API_KEY        the caller's key. Optional for the keyless tools.
  TILLA_API_BASE       default https://api.tillacrypto.com  (dev: http://127.0.0.1:8898)
  TILLA_MCP_TRANSPORT  "stdio" (default, for local agents) or "http" (remote/hosted)
  TILLA_MCP_HOST       http transport bind host (default 127.0.0.1)
  TILLA_MCP_PORT       http transport port    (default 8971)

Run:
  Local (stdio):   python tilla_mcp.py
  Remote (http):   TILLA_MCP_TRANSPORT=http python tilla_mcp.py
                   (hosted at https://mcp.tillacrypto.com/mcp: each caller sends its own key as X-API-Key,
                   Authorization: Bearer or ?key=; TILLA_API_KEY is ignored there)
"""
from __future__ import annotations

import json
import os
import sys
import time

import httpx

API_BASE = os.environ.get("TILLA_API_BASE", "https://api.tillacrypto.com").rstrip("/")
API_KEY = os.environ.get("TILLA_API_KEY", "").strip()
SIGNUP_URL = "https://tillacrypto.com"
TIMEOUT = httpx.Timeout(30.0, connect=8.0)
LAYERS = ("raw", "node")   # 2026-11-26: deep history retired, derived not sold

# The API route each tool calls.
TOOL_ROUTES = {
    "tilla_status": ("GET", "/v1/status"),
    "tilla_tiers": ("GET", "/v1/tiers"),
    "tilla_inventory": ("GET", "/v1/inventory"),
    "tilla_window": ("GET", "/v1/{tier}/raw/{lane}"),       # and /node/
    "tilla_latest": ("GET", "/v1/{tier}/raw/{lane}"),
    "tilla_usage": ("GET", "/v1/usage"),
}

INSTRUCTIONS = (
    "TILLA serves 133,616 datapoints of raw market data and its own Bitcoin node on one UTC "
    "clock. Call `tilla_docs` to read the whole manual (every call and plan) in one go. `tilla_tick` returns every series the key holds for the minute just closed in one call, and `tilla_changes` every repaired cell. Use `tilla_status` to check the feed is live and `tilla_tiers` to see the plans. "
    "With a key: call `tilla_inventory` FIRST to get the exact series names the key holds "
    "(never invent a name), then `tilla_latest` for the newest bar or `tilla_window` for a "
    "range (page with the returned `next_start` while `more` is true). For a whole market at once - "
    "every BTC series plus its ETFs and miners, or one stock, pair or commodity - call `tilla_markets` "
    "for the ids and `tilla_market` with one. `tilla_usage` shows "
    "the key's budget. NO KEY? Call `tilla_free_key` - it returns a free key at once (no account) - then pass it as "
    "`api_key` to every tool. "
    "TILLA SCAN - check ANY data set before you trust it (CSV, TSV, JSON, Parquet, SQLite, .gz; market data or not): "
    "1) `tilla_scan` with `data` (the file's text) or `url` (a public link) and `filename` -> a health score, the "
    "faults and looks by check, and a `scan_id`; 2) `tilla_scan_findings(scan_id, level='FAULT')` -> every finding "
    "with the rows it was seen on, why and what to check; 3) `tilla_scan_validate(scan_id, max_faults=0, "
    "min_health_pct=95)` -> pass / fail against the user's rules (use it before a backtest or a model run); "
    "4) `tilla_scan_compare(a, b)` -> what changed after a fix. Free: 5 scans a day, 10 million cells, no key. "
    "Unlimited and any size: pass a paid key as `api_key` (the TILLA Scan plan $10/month, or Builder, Pro, Max)."
)


# ── http helpers ──────────────────────────────────────────────────────────────
_MCP = None      # the running FastMCP, set by build()
HOSTED = False   # True when served over http (mcp.tillacrypto.com): every caller brings its OWN key


def _request():
    """The caller's HTTP request when hosted, else None."""
    if not (HOSTED and _MCP is not None):
        return None
    try:
        return _MCP.get_context().request_context.request
    except Exception:  # noqa: BLE001
        return None


import contextvars                                                     # noqa: E402
_ARG_KEY = contextvars.ContextVar("tilla_arg_key", default="")      # a key handed to the tool itself (2.1)


def _use(api_key: str | None) -> None:
    """2.1 (2026-11-28): every tool that needs a key also takes `api_key`, so an agent that just got a free key from
    tilla_free_key - or any client that cannot set a header - uses it in the same chat. It wins over the header."""
    _ARG_KEY.set((api_key or "").strip())


def _key() -> str:
    """The key handed to the tool (api_key) first. Local (stdio): TILLA_API_KEY. Hosted: the caller's own key from
    X-API-Key, Authorization: Bearer or ?key= - NEVER the server's environment, so a hosted server can never hand one
    caller another's plan."""
    if _ARG_KEY.get():
        return _ARG_KEY.get()
    if not HOSTED:
        return API_KEY
    req = _request()
    if req is None:
        return ""
    k = req.headers.get("x-api-key") or ""
    a = req.headers.get("authorization") or ""
    if not k and a.lower().startswith("bearer "):
        k = a[7:]
    return (k or req.query_params.get("key") or "").strip()


def _headers(auth: bool) -> dict:
    h = {"Accept": "application/json", "User-Agent": "tilla-mcp/2.1"}
    k = _key()
    if auth and k:
        h["X-API-Key"] = k
    req = _request()
    ip = req.headers.get("cf-connecting-ip") if req is not None else None
    if ip:   # Cloudflare's own client address, so the API's per-address limits see the real caller
        h["X-Forwarded-For"] = ip
    return h


def _need_key() -> dict | None:
    if not _key():
        return {"error": "no_api_key",
                "message": ("This tool needs a TILLA API key. Call tilla_free_key to get a free one now (no account), "
                            "then pass it as api_key to this tool. Or connect with ?key=<key> on the server URL, the "
                            "X-API-Key header, or Authorization: Bearer <key>." if HOSTED else
                            "This tool needs a TILLA API key. Call tilla_free_key for a free one and pass it as "
                            "api_key, or set the TILLA_API_KEY environment variable to a tk_live_... key."),
                "get_a_free_key": "tilla_free_key (this server) or " + SIGNUP_URL}
    return None


def _safe_json(r: httpx.Response) -> dict:
    try:
        return r.json()
    except Exception:  # noqa: BLE001
        return {"raw": r.text[:500]}


def _get(path: str, auth: bool, params: dict | None = None) -> dict:
    """GET {API_BASE}{path}. Parsed JSON, or a structured {error,...} an agent can act on."""
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=TIMEOUT) as c:
            r = c.get(API_BASE + path, headers=_headers(auth),
                      params={k: v for k, v in (params or {}).items() if v is not None})
    except Exception as e:  # noqa: BLE001  network / DNS / TLS
        if HOSTED:
            print("[call] %s unreachable %.2fs" % (path, time.perf_counter() - t0), file=sys.stderr, flush=True)
        return {"error": "unreachable",
                "message": "Could not reach the TILLA API at %s (%s)." % (API_BASE, type(e).__name__)}
    # ONE LINE PER CALL WHEN HOSTED (2026-11-03): the route, the API's status and the seconds - never the key (it
    # travels in a header) - so the MCP window and data\health\mcp\mcp.db show every agent call. Not in stdio mode,
    # where the agent's own client owns this process's output.
    if HOSTED:
        print("[call] %s %s %.2fs" % (path, r.status_code, time.perf_counter() - t0), file=sys.stderr, flush=True)
    if r.status_code == 401:
        return {"error": "unauthorized", "status": 401,
                "message": "No API key was sent. Get a free key at " + SIGNUP_URL}
    if r.status_code == 403:
        return {"error": "forbidden", "status": 403,
                "message": _safe_json(r).get("error") or "That key or that data is outside the plan. "
                           "See tilla_tiers and tilla_inventory."}
    if r.status_code == 429:
        return {"error": "rate_limited", "status": 429,
                "retry_after_seconds": r.headers.get("Retry-After"),
                "remaining_this_minute": r.headers.get("X-RateLimit-Remaining"),
                "message": _safe_json(r).get("error") or "A rate limit or daily budget was hit."}
    if r.status_code >= 400:
        return {"error": "http_error", "status": r.status_code,
                "message": _safe_json(r).get("error", r.text[:200])}
    return _safe_json(r)


def _names(series) -> str | None:
    """Accept a list or a comma string; return the comma string the API expects."""
    if not series:
        return None
    if isinstance(series, (list, tuple)):
        return ",".join(str(c).strip() for c in series if str(c).strip())
    return ",".join(p.strip() for p in str(series).split(",") if p.strip())


_TIER = {}      # key -> its tier (2.1: was ONE value for the whole hosted server - the first caller's plan for all)


def _my_tier() -> str | dict:
    """The calling key's own tier, asked once per key of /v1/usage - the tier goes in the data path."""
    k = _key()
    if k in _TIER:
        return _TIER[k]
    u = _get("/v1/usage", auth=True)
    if "tier" not in u:
        return u
    if len(_TIER) > 5000:
        _TIER.clear()
    _TIER[k] = u["tier"]
    return _TIER[k]


def _post(path: str, body: dict | None = None) -> dict:
    """POST {API_BASE}{path} with no key (the free-key route). Parsed JSON or a structured error."""
    try:
        with httpx.Client(timeout=TIMEOUT) as c:
            r = c.post(API_BASE + path, headers=_headers(False), json=body or {})
    except Exception as e:  # noqa: BLE001
        return {"error": "unreachable", "message": "Could not reach the TILLA API (%s)." % type(e).__name__}
    if HOSTED:
        print("[call] POST %s %s" % (path, r.status_code), file=sys.stderr, flush=True)
    if r.status_code == 429:
        return {"error": "rate_limited", "status": 429, "message": _safe_json(r).get("error") or "Too many requests."}
    if r.status_code >= 400:
        return {"error": "http_error", "status": r.status_code, "message": _safe_json(r).get("error", r.text[:200])}
    return _safe_json(r)


# ── the tools, as plain functions (registered with MCP below) ────────────────
def tilla_about() -> dict:
    """What TILLA is, who it's for, and how to start. No API key needed."""
    return {
        "product": "TILLA - market data on one clock",
        "what": "The sources' own values - 12,927 US stocks and ETFs, 524 coins, 78 coin futures, 68 FX pairs, "
                "indices, commodities, rates, macro and spot ETF flows - and blocks from our own Bitcoin node. Every value sits on a UTC bar: intraday "
                "labelled by its close (bar T covers (T-1, T]), daily and slower by the date of the day or period it "
                "covers (the per-coin daily table is still labelled by its close, being moved). Stock 1-minute and "
                "hourly bars are IEX, stock daily bars SIP; index and commodity columns track their US ETFs.",
        "covers": ["crypto spot and derivatives (funding, open interest, long/short, premium index)",
                   "equities and ETFs", "FX", "commodity and index proxies", "rates and macro",
                   "sentiment and flows", "our own Bitcoin node (every plan)"],
        "empty_values": "A closed market carries its last real print; an open market with no print, "
                        "is empty and named - never invented.",
        "get_a_free_key": SIGNUP_URL,
        "docs": "https://tillacrypto.com/#docs",
        "openapi": "https://api.tillacrypto.com/openapi.json",   # R603: the public address, never the hosted server's internal base
        "tools": sorted(f.__name__ for f in TOOLS),   # R753: all 22, from the one list that registers them
        "connect": "Any MCP client: https://mcp.tillacrypto.com/mcp with your key as the X-API-Key header (a client "
                   "that takes no headers: ?key=YOUR_KEY). No key yet? Call tilla_free_key.",
    }


def tilla_status() -> dict:
    """The newest 1-minute bar and the tiers served. No API key needed."""
    return _get("/v1/status", auth=False)


def tilla_tiers() -> dict:
    """The public plans: price, history cap, request limits and size. No API key needed."""
    return _get("/v1/tiers", auth=False)


def tilla_inventory(layer: str | None = None, lane: str | None = None, api_key: str | None = None) -> dict:
    """Exactly what the caller's key holds. No arguments: every lane per layer with its series
    count. layer=raw|node and lane=1min|hour|daily|...: every series name there. Call
    this before tilla_latest / tilla_window and use the names it returns. Needs an API key: pass it as api_key (a free one from tilla_free_key), or connect with ?key=<key>."""
    _use(api_key)
    return _need_key() or _get("/v1/inventory", auth=True, params={"layer": layer, "lane": lane})


def tilla_window(series=None, layer: str = "raw", lane: str = "1min", start: str | None = None,
                 end: str | None = None, limit: int = 1000, period: str | None = None, markets=None,
                 fields=None, api_key: str | None = None) -> dict:
    """A window of bars. Name exactly what you want, one of: `series` = comma-separated names (at most 200) from
    tilla_inventory, or a pattern like 'eurusd_*' / '*_close'; or `markets` + `fields` ('eurusd,gbpusd' + 'close' ->
    eurusd_close, gbpusd_close). Stocks, ETFs and coins by symbol (AAPL, BTC) are bars: GET /v1/<tier>/bars/<lane>
    ?kind=stocks|coins&markets=... (see tilla_markets). layer = raw | node; lane = 1min, 5min, hour,
    daily, ... start/end = 'YYYY-MM-DD[ HH:MM[:SS]]' UTC inclusive, or period = 30d 2m 6m 1y all; no start = the
    newest bars. limit <= 50000. When `more` is true, call again with start = `next_start`. Needs an API key: pass it as api_key (a free one from tilla_free_key), or connect with ?key=<key>."""
    _use(api_key)
    miss = _need_key()
    if miss:
        return miss
    if layer not in LAYERS:
        return {"error": "bad_layer", "message": "layer is raw or node"}
    t = _my_tier()
    if isinstance(t, dict):
        return t
    return _get("/v1/%s/%s/%s" % (t, layer, lane), auth=True,
                params={"series": _names(series), "markets": _names(markets), "fields": _names(fields),
                        "start": start, "end": end, "period": period, "limit": int(limit)})


def tilla_latest(series, layer: str = "raw", lane: str = "1min", api_key: str | None = None) -> dict:
    """The newest bar of the named series on one lane. Needs an API key: pass it as api_key (a free one from tilla_free_key), or connect with ?key=<key>."""
    return tilla_window(series, layer=layer, lane=lane, limit=1, api_key=api_key)


def tilla_usage(api_key: str | None = None) -> dict:
    """The caller's plan and budget right now: tier, history days, limits, used today. Needs an API key: pass it as api_key (a free one from tilla_free_key), or connect with ?key=<key>."""
    _use(api_key)
    return _need_key() or _get("/v1/usage", auth=True)


def tilla_markets() -> dict:
    """Every market TILLA carries - crypto, US stocks and ETFs, FX, macro - with its category, its related markets,
    how many series each plan holds of it, and its lanes. No API key needed. Use the `id` with tilla_market."""
    return _get("/v1/markets", auth=False)


def tilla_market(market: str, lane: str = "1min", layer: str = "raw", related: bool = False,
                 period: str | None = None, limit: int = 500, api_key: str | None = None) -> dict:
    """One market in one call: every series of `market` (an id from tilla_markets, e.g. btc, nvda, eurusd, gold) the
    key holds on `lane`, on one clock. layer = raw | node | all. related=True adds its connected
    markets (btc: its ETFs and miners). period = 1d 7d 30d 2m 3m 6m 1y 2y 3y all. At most 200 columns an answer:
    `series_next_offset` names the next page. Needs an API key: pass it as api_key (a free one from tilla_free_key), or connect with ?key=<key>."""
    _use(api_key)
    miss = _need_key()
    if miss:
        return miss
    t = _my_tier()
    if isinstance(t, dict):
        return t
    return _get("/v1/%s/market/%s" % (t, market), auth=True,
                params={"lane": lane, "layer": layer, "related": "1" if related else None, "period": period,
                        "limit": int(limit)})


def tilla_sample(tier: str = "free") -> dict:
    """TILLA's free sample, the same for every plan, no key needed: what it holds and where to download it - the
    FULL DAY (one whole UTC day of every raw and node raw table, SQLite, /v1/sample/day.db) and ONE TICK (every
    datapoint at one moment, CSV, /v1/sample/tick.csv). `tier` is accepted for older callers and ignored: every plan
    holds the same data, plans differ only by history (2026-11-25)."""
    return _get("/v1/sample/day", auth=False)


def tilla_health() -> dict:
    """The newest bar of every lane on every layer - is the data current? No API key needed."""
    return _get("/v1/health", auth=False)


def tilla_docs() -> dict:
    """The whole API manual in one call, no key needed: every call, every parameter, every plan, how paging, tick,
    resume, changes and bulk work. Read this first when you need to know how to do anything."""
    try:
        with httpx.Client(timeout=TIMEOUT) as c:
            r = c.get(SIGNUP_URL + "/llms-full.txt", headers={"User-Agent": "tilla-mcp/2.0"})
        return {"docs": r.text, "calls": _get("/v1", auth=False)}
    except Exception as e:  # noqa: BLE001
        return {"error": "unreachable", "message": "Could not read the docs (%s)." % type(e).__name__}


def tilla_tick(at: str | None = None, lanes: str | None = None, api_key: str | None = None) -> dict:
    """Your whole plan, live, in one call: every series the key holds on every lane that closed at a boundary (`at` =
    'YYYY-MM-DD HH:MM', default the minute just closed). Per lane: bar, complete, series, values. Needs a key (api_key or
    ?key=; a free one from tilla_free_key)."""
    _use(api_key)
    miss = _need_key()
    if miss:
        return miss
    t = _my_tier()
    if isinstance(t, dict):
        return t
    return _get("/v1/%s/tick" % t, auth=True, params={"at": at, "lanes": lanes})


def tilla_changes(since: str, api_key: str | None = None) -> dict:
    """Every value our checks repaired since `since` ('YYYY-MM-DD HH:MM:SS') that the key holds, with its value now -
    apply them and a kept copy stays correct. Pass the answer's `until` as the next since. Needs a key (api_key or
    ?key=; a free one from tilla_free_key)."""
    _use(api_key)
    miss = _need_key()
    if miss:
        return miss
    t = _my_tier()
    if isinstance(t, dict):
        return t
    return _get("/v1/%s/changes" % t, auth=True, params={"since": since})


def tilla_search(q: str, limit: int = 25) -> dict:
    """FIND ANYTHING (no key needed): every series name, stock / ETF / coin / futures symbol and main market matching `q`
    (e.g. 'btc', 'aapl', 'yield', 'etf', 'cpi'), each with its lanes, its first real bar and the exact call. Start here
    when you do not know a name; then tilla_coverage for its history, tilla_window / tilla_latest for the data."""
    return _get("/v1/search", auth=False, params={"q": q, "limit": int(limit)})


def tilla_coverage(series: str | None = None, markets: str | None = None, kind: str | None = None) -> dict:
    """HOW FAR BACK, AND IS IT CURRENT (no key needed): for named series (`series` = 'eurusd_close,ust_10y') or symbols
    (`markets` = 'AAPL,btc', kind = stocks | coins | futures) - the first real bar and the newest bar on every lane,
    and the day each plan's history starts. Times are UTC; a bar labelled T covers (T-1, T]."""
    return _get("/v1/coverage", auth=False, params={"series": _names(series), "markets": _names(markets),
                                                   "kind": kind})


def tilla_export(series: str | None = None, markets: str | None = None, lane: str = "daily", layer: str = "raw",
                 start: str | None = None, end: str | None = None, fmt: str = "csv", kind: str | None = None,
                 api_key: str | None = None) -> dict:
    """A DOWNLOADABLE SLICE: the exact link (and a curl command) that downloads `series` (named, e.g. 'eurusd_close')
    or `markets` (symbols, e.g. 'AAPL,MSFT' / 'btc' with kind=coins) on one `lane` from `start` to `end` as csv,
    ndjson or parquet - inside the key's plan. `kind` (stocks|coins|futures|funding|premium) with NO `markets` and a
    `start` day = that WHOLE table for that UTC day as ONE file (a month YYYY-MM on daily): GET /v1/{tier}/table.
    The file comes straight from the API with the key in the X-API-Key header; it is not passed through this chat.
    Whole months of everything as ready files: GET /v1/{tier}/files (Pro and up). Needs a key (api_key or ?key=)."""
    _use(api_key)
    miss = _need_key()
    if miss:
        return miss
    t = _my_tier()
    if isinstance(t, dict):
        return t
    import urllib.parse as _up
    if fmt not in ("csv", "ndjson", "parquet"):
        return {"error": "bad_request", "message": "fmt is csv, ndjson or parquet."}
    if markets:
        path = "/v1/%s/bars/%s" % (t, lane)
        q = {"markets": _names(markets), "kind": kind, "start": start, "end": end, "format": fmt}
    elif kind and start:
        if fmt == "ndjson":
            return {"error": "bad_request", "message": "A whole-table file is parquet or csv."}
        path = "/v1/%s/table/%s" % (t, lane)
        q = {"kind": kind, "date": start[:7] if lane == "daily" else start[:10], "format": fmt}
    elif series:
        # R749: bulk export is Pro and above - Free and Builder get the window route, which every plan has
        if t in ("pro", "max", "enterprise"):
            path = "/v1/%s/export/%s/%s" % (t, layer, lane)
            q = {"series": _names(series), "start": start, "end": end, "format": fmt}
        else:
            path = "/v1/%s/%s/%s" % (t, layer, lane)
            q = {"series": _names(series), "start": start, "end": end, "format": fmt, "limit": 50000}
    else:
        return {"error": "bad_request", "message": "Give `series` (named), `markets` (symbols), or `kind` with a "
                "`start` day for one whole table."}
    url = "https://api.tillacrypto.com" + path + "?" + _up.urlencode({k: v for k, v in q.items() if v})
    return {"url": url, "plan": t, "format": fmt,
            "curl": 'curl -H "X-API-Key: YOUR_KEY" -o tilla.%s "%s"' % ("csv" if fmt == "csv" else fmt, url),
            "python": "requests.get(%r, headers={'X-API-Key': key}).content" % url,
            "note": "Inside your plan's history; a start before it is clipped and the answer says so (X-Tilla-Clipped)."}


def tilla_free_key() -> dict:
    """Get a FREE TILLA API key right now - no account, no card (one per person per day). The free plan holds all
    133,616 datapoints (US stocks and ETFs, coins, futures, FX, rates, macro, our own Bitcoin node) with the last 30
    days of history, 100 requests a minute. Use the returned key at once: pass it as `api_key` to tilla_inventory,
    tilla_latest, tilla_window, tilla_market, tilla_tick, tilla_changes and tilla_usage. Shown once - tell the user to
    keep it; a key they can rotate comes with a free account at https://tillacrypto.com."""
    r = _post("/v1/demo_key")
    if r.get("error"):
        return r
    if r.get("have"):
        return {"key": None, "message": "This address already took today's free key. The user can make a free "
                "account at https://tillacrypto.com (Data API, Get a free key) for a key of their own, or use the "
                "key they got earlier today.", "signup": SIGNUP_URL}
    return {"key": r.get("key"), "tier": r.get("tier", "free"),
            "use_it": "Pass this key as api_key to every TILLA tool in this conversation. To connect any MCP client "
                      "with it: https://mcp.tillacrypto.com/mcp?key=" + str(r.get("key")),
            "free_plan": "all 133,616 datapoints, last 30 days, 100 requests a minute",
            "note": "Shown once. Keep it. Upgrade or rotate at https://tillacrypto.com"}


SCAN_MAX_TEXT = 5 * 1024 * 1024        # pasted data (free)
SCAN_MAX_URL = 100 * 1024 * 1024       # a linked file (free)
# R736 (his word 2026-11-29: "the paid is unlimited and unlimited sized files"): a paid key has no cell cap and no
# count; the byte ceilings below are the server's own safety (its disk, RAM and the hidden browser), not a plan limit.
SCAN_MAX_TEXT_PAID = 50 * 1024 * 1024
SCAN_MAX_URL_PAID = 1024 * 1024 * 1024
SCAN_SLOTS = 2                         # scans at once on this server (each is a hidden browser)
_SCAN_LOCK = None
_SCAN_BUSY = set()                     # callers with a scan running now: one at a time per caller
_SCANS = {}                            # R736: scan_id -> (time, the whole result) for 1 hour - findings only, no file


def _scan_of(scan_id: str) -> dict | None:
    v = _SCANS.get(str(scan_id or ""))
    if not v or time.time() - v[0] > 3600:
        return None
    return v[1]


def tilla_scan_findings(scan_id: str, check: str | None = None, column: str | None = None, level: str | None = None,
                        offset: int = 0, limit: int = 50) -> dict:
    """Every finding of a TILLA Scan run (its `scan_id`, kept 1 hour), paged: filter by `check` (e.g. 'gap',
    'duplicate', 'frozen'), `column`, `level` (FAULT | LOOK). Each finding names the rows it was seen on, why it was
    flagged and what to check. No key needed."""
    r = _scan_of(scan_id)
    if r is None:
        return {"error": "unknown_scan", "message": "No scan with that id in the last hour - run tilla_scan again."}
    fs = r.get("findings") or []

    def ok(f):
        s = json.dumps(f, default=str).lower()
        return ((not check or check.lower() in s) and (not column or column.lower() in s)
                and (not level or level.lower() in s))
    sel = [f for f in fs if ok(f)]
    o, n = max(0, int(offset)), max(1, min(int(limit), 200))
    return {"scan_id": scan_id, "total": len(sel), "offset": o, "findings": sel[o:o + n],
            "next_offset": o + n if o + n < len(sel) else None}


def tilla_scan_validate(scan_id: str, max_faults: int = 0, max_looks: int | None = None,
                        min_health_pct: float | None = None) -> dict:
    """Does a scanned data set meet YOUR rules? From a TILLA Scan run (`scan_id`): pass / fail on each rule - at most
    `max_faults` faults (default 0), at most `max_looks` looks, a health score of at least `min_health_pct` - and the
    verdict. Use it before a backtest or a model run. No key needed."""
    r = _scan_of(scan_id)
    if r is None:
        return {"error": "unknown_scan", "message": "No scan with that id in the last hour - run tilla_scan again."}
    rules = [("faults <= %d" % max_faults, (r.get("faults") or 0) <= max_faults, r.get("faults"))]
    if max_looks is not None:
        rules.append(("looks <= %d" % max_looks, (r.get("looks") or 0) <= max_looks, r.get("looks")))
    if min_health_pct is not None:
        h = r.get("health_pct")
        rules.append(("health >= %s%%" % min_health_pct, h is not None and h >= min_health_pct, h))
    return {"scan_id": scan_id, "file": r.get("file"), "pass": all(x[1] for x in rules),
            "rules": [{"rule": a, "pass": b, "value": c} for a, b, c in rules]}


def tilla_scan_compare(scan_id_a: str, scan_id_b: str) -> dict:
    """Compare two TILLA Scan runs (two files, or one file before and after a fix): rows, cells, faults, looks, health
    and every check whose count changed. No key needed."""
    a, b = _scan_of(scan_id_a), _scan_of(scan_id_b)
    if a is None or b is None:
        return {"error": "unknown_scan", "message": "Both scan ids must be from the last hour - run tilla_scan again."}

    def by_check(r):
        out = {}
        for f in r.get("findings") or []:
            k = str(f.get("check") or f.get("kind") or f.get("title") or "?")
            out[k] = out.get(k, 0) + 1
        return out
    ca, cb = by_check(a), by_check(b)
    return {"a": {k: a.get(k) for k in ("file", "rows", "cells", "faults", "looks", "health_pct")},
            "b": {k: b.get(k) for k in ("file", "rows", "cells", "faults", "looks", "health_pct")},
            "checks_changed": {k: {"a": ca.get(k, 0), "b": cb.get(k, 0)} for k in sorted(set(ca) | set(cb))
                               if ca.get(k, 0) != cb.get(k, 0)}}


def _public_url(u: str) -> bool:
    """Only plain http(s) to a public address - never this machine or a private network (SSRF)."""
    import ipaddress
    import socket
    import urllib.parse
    p = urllib.parse.urlsplit(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    try:
        for fam, _t, _p, _c, sa in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80)):
            ip = ipaddress.ip_address(sa[0])
            if not _public_ip(ip):
                return False
    except Exception:  # noqa: BLE001
        return False
    return True


def _private_peer(r) -> bool:
    """R736: the address the download ACTUALLY connected to. _public_url checks the name before the download; a DNS
    answer that changes in between (rebinding) could still land on this machine or a private network - so the open
    connection's own peer is checked too, and a private one ends the download."""
    import ipaddress
    try:
        peer = r.extensions["network_stream"].get_extra_info("server_addr")
        ip = ipaddress.ip_address(peer[0])
    except Exception:  # noqa: BLE001 - no peer to read: refuse, never guess
        return True
    return not _public_ip(ip)


def _public_ip(ip) -> bool:
    """R753: only a globally routable address may be fetched - is_global also refuses shared (100.64/10, Tailscale and
    carrier networks), benchmarking and documentation ranges the old private / loopback / link-local list let pass.
    An IPv4 address mapped into IPv6 is judged as itself."""
    m = getattr(ip, "ipv4_mapped", None)
    ip = m or ip
    return ip.is_global and not ip.is_multicast


def _scan_ticket() -> dict:
    """R736: one scan = one ticket from the API, by the caller's address (forwarded) and key - the same count as the
    website's scans (free 5 a UTC day; a paid key unlimited)."""
    try:
        with httpx.Client(timeout=TIMEOUT) as c:
            r = c.post(API_BASE + "/v1/scan_ticket", headers=_headers(True), json={})
    except Exception as e:  # noqa: BLE001
        return {"error": "unreachable", "message": "Could not reach the TILLA API (%s)." % type(e).__name__}
    j = _safe_json(r)
    if r.status_code == 429:
        return {"error": "scan_limit", "status": 429, "message": j.get("error") or "Free scans for today are used up.",
                "plans": j.get("plans", SIGNUP_URL), "resets": j.get("resets", "at 00:00 UTC")}
    if r.status_code >= 400:
        return {"error": "http_error", "status": r.status_code, "message": j.get("error", r.text[:200])}
    return j


def tilla_scan(data: str | None = None, url: str | None = None, filename: str | None = None,
               api_key: str | None = None) -> dict:
    """TILLA Scan - a data-quality check of ANY table. Free: 5 scans a day (no key needed), pasted text up to 5 MB or a
    linked file up to 100 MB, 10 million cells. With a paid key (api_key): unlimited scans, no cell cap, text up to
    50 MB, linked files up to 1 GB. Give `data` (the file's text: CSV, TSV or JSON) or `url` (a public link to a CSV,
    TSV, JSON, Parquet, SQLite or .gz file) and optionally `filename` (e.g. prices.csv - it tells the reader the
    format). It finds, per table and column: missing time steps, duplicate or out-of-order times, rows repeated whole,
    repeated ids, frozen values, impossible values (negative prices, high < low), values far outside the rest, empty
    cells, text in number columns, unit changes, placeholders, broken text, keys and totals that do not add up. Each
    finding is a FAULT (wrong in any data set) or a LOOK (often a fault, sometimes real - check it). Returns a health
    score, the counts by check, the first findings and a `scan_id` (kept 1 hour): NEXT call `tilla_scan_findings`
    (every finding, with rows), `tilla_scan_validate` (pass / fail on your rules) or `tilla_scan_compare` (two runs).
    It is the same scanner as https://tillacrypto.com (TILLA Scan). Unlimited scans: a paid key (the TILLA Scan plan
    $10/month, or Builder, Pro, Max) as `api_key`. The data is read, checked and deleted at once - only the findings
    are kept, 1 hour, under the unguessable scan_id; never the file."""
    import shutil
    import subprocess
    import tempfile
    import threading
    global _SCAN_LOCK
    if not HOSTED:
        return {"error": "hosted_only", "message": "TILLA Scan runs on the hosted server: connect "
                "https://mcp.tillacrypto.com/mcp, or open https://tillacrypto.com and use TILLA Scan in the browser."}
    if not data and not url:
        return {"error": "bad_request", "message": "Give `data` (the file's text) or `url` (a public link)."}
    _use(api_key)
    if _SCAN_LOCK is None:
        _SCAN_LOCK = threading.BoundedSemaphore(SCAN_SLOTS)
    req = _request()
    caller = ((req.headers.get("cf-connecting-ip") if req is not None else None) or "local") + "|" + _key()[:16]
    if caller in _SCAN_BUSY:
        return {"error": "busy", "message": "Your previous scan is still running - wait for its answer first."}
    tk = _scan_ticket()
    if tk.get("error"):
        return tk
    paid = bool(tk.get("unlimited"))
    max_text, max_url = (SCAN_MAX_TEXT_PAID, SCAN_MAX_URL_PAID) if paid else (SCAN_MAX_TEXT, SCAN_MAX_URL)
    name = os.path.basename(filename or (url or "").split("?")[0].rstrip("/")) or "data.csv"
    if "." not in name:
        name += ".csv"
    _SCAN_BUSY.add(caller)
    d = tempfile.mkdtemp(prefix="tilla_scan_")
    try:
        f = os.path.join(d, name)
        if data:
            b = data.encode("utf-8")
            if len(b) > max_text:
                return {"error": "too_big", "message": "Pasted data is limited to %d MB - give a public `url` (%s)."
                        % (max_text // 1048576, "1 GB" if paid else "100 MB")}
            open(f, "wb").write(b)
        else:
            if not _public_url(url):
                return {"error": "bad_url", "message": "Only a public http(s) link can be scanned."}
            n = 0
            with httpx.Client(timeout=httpx.Timeout(60.0, connect=10.0), follow_redirects=False) as c:
                with c.stream("GET", url, headers={"User-Agent": "tilla-scan/1.0"}) as r:
                    if _private_peer(r):
                        return {"error": "bad_url", "message": "Only a public http(s) link can be scanned."}
                    if r.status_code >= 400:
                        return {"error": "fetch_failed", "message": "The link answered HTTP %d." % r.status_code}
                    with open(f, "wb") as fh:
                        for chunk in r.iter_bytes():
                            n += len(chunk)
                            if n > max_url:
                                return {"error": "too_big", "message": "Linked files are limited to %s."
                                        % ("1 GB" if paid else "100 MB - unlimited scans with a paid plan, files up to 1 GB")}
                            fh.write(chunk)
        if not _SCAN_LOCK.acquire(timeout=120):
            return {"error": "busy", "message": "The scanner is busy - try again in a minute."}
        try:
            t0 = time.perf_counter()
            p = subprocess.run([sys.executable, os.path.abspath(__file__), "--scan-worker", f,
                                "paid" if paid else "free"], capture_output=True,
                               text=True, timeout=900 if paid else 180, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        finally:
            _SCAN_LOCK.release()
        print("[call] scan %s %d bytes %.1fs" % (os.path.splitext(name)[1], os.path.getsize(f),
                                                 time.perf_counter() - t0), file=sys.stderr, flush=True)
        try:
            out = json.loads(p.stdout.strip().splitlines()[-1])
        except Exception:  # noqa: BLE001
            return {"error": "scan_failed", "message": (p.stderr or p.stdout or "no output")[-300:]}
        # R736 (the outside review: "compact by default, detailed on demand"): the answer is the summary and the
        # first 20 findings; every finding is kept 1 hour under an unguessable scan_id for tilla_scan_findings /
        # _validate / _compare. Only the findings are kept, never the file (deleted below).
        if isinstance(out, dict) and isinstance(out.get("findings"), list):
            import secrets
            sid = secrets.token_urlsafe(12)
            now = time.time()
            for k in [k for k, v in _SCANS.items() if now - v[0] > 3600]:
                _SCANS.pop(k, None)
            _SCANS[sid] = (now, dict(out))
            out = dict(out, scan_id=sid, findings=out["findings"][:20],
                       more="tilla_scan_findings(scan_id=...) pages every finding for 1 hour; tilla_scan_validate "
                            "judges it against your rules; tilla_scan_compare diffs two scans")
        return out
    except subprocess.TimeoutExpired:
        return {"error": "scan_timeout", "message": "The scan took over 3 minutes - try a smaller file."}
    finally:
        shutil.rmtree(d, ignore_errors=True)
        _SCAN_BUSY.discard(caller)


def _scan_worker(path: str, mode: str = "free") -> None:
    """Runs in its own process (tilla_scan): the site's own scanner in a hidden browser, the file dropped in, the run's
    report read back. Prints one JSON line."""
    from playwright.sync_api import sync_playwright
    res = {"error": "scan_failed", "message": "the scanner gave no result"}
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        try:
            pg = b.new_page()
            pg.goto(SIGNUP_URL + "/", wait_until="domcontentloaded", timeout=60000)

            def until(js, secs):                 # the page's own policy forbids eval: poll with plain evaluate
                end = time.time() + secs
                while time.time() < end:
                    if pg.evaluate(js):
                        return True
                    pg.wait_for_timeout(150)
                return False
            until("typeof enterApp==='function' && typeof VY_RUNS!=='undefined'", 60)
            pg.evaluate("enterApp('verity')")
            # R736: the ticket was taken on the server (by the caller's address and key) - the page must not take a
            # second one from this machine's own address; a paid ticket lifts the cell cap
            pg.evaluate("window.vyTicketPass=%s" % json.dumps("paid" if mode == "paid" else "free"))
            pg.set_input_files("#vyFile", path)
            until("VY_RUNS.length>0 || !!(document.querySelector('#vyOut .vy-ok')||{}).innerText", 150)
            run = pg.evaluate("VY_RUNS.length?VY_RUNS[VY_RUNS.length-1]:null")
            if run:
                fs = run.get("findings") or []
                res = {"file": run.get("file"), "kind": run.get("kind"), "seconds": run.get("secs"),
                       "tables": run.get("tables"), "rows": run.get("rows"), "cells": run.get("cells"),
                       "faults": run.get("faults"), "looks": run.get("looks"),
                       "health_pct": round(run["health"], 2) if isinstance(run.get("health"), (int, float)) else None,
                       "verdict": ("%d fault(s) to fix" % run.get("faults")) if run.get("faults") else
                                  ("no faults; %d thing(s) to look at" % run.get("looks") if run.get("looks") else
                                   "clean: no faults, nothing to look at"),
                       "findings": fs, "findings_total": len(fs),
                       "levels": {"FAULT": "wrong in any data set",
                                  "LOOK": "often a fault, sometimes real - check it against the source"},
                       "engine": "TILLA Scan (the same scanner as https://tillacrypto.com)"}
            else:
                res = {"message": pg.inner_text("#vyOut")[:500]}
        finally:
            b.close()
    print(json.dumps(res, default=str))


TOOL_ROUTES.update({"tilla_tick": ("GET", "/v1/{tier}/tick"), "tilla_changes": ("GET", "/v1/{tier}/changes")})
TOOL_ROUTES.update({"tilla_search": ("GET", "/v1/search"), "tilla_coverage": ("GET", "/v1/coverage"),
                    "tilla_export": ("GET", "/v1/{tier}/export/{layer}/{lane}")})
TOOL_ROUTES.update({"tilla_markets": ("GET", "/v1/markets"),
                    "tilla_market": ("GET", "/v1/{tier}/market/{subject}"),
                    "tilla_sample": ("GET", "/v1/sample/{name}"),
                    "tilla_health": ("GET", "/v1/health")})
TOOLS = (tilla_about, tilla_status, tilla_tiers, tilla_inventory, tilla_window, tilla_latest, tilla_usage,
         tilla_markets, tilla_market, tilla_sample, tilla_health, tilla_docs, tilla_tick,
         tilla_changes, tilla_free_key, tilla_scan,
         tilla_search, tilla_coverage, tilla_export, tilla_scan_findings, tilla_scan_validate, tilla_scan_compare)


# ── every tool input, described (R753) - by name, or (tool, name) where one tool means something else ───────────
PARAM_DOC = {
    "api_key": "Your TILLA key (tk_live_...). Leave out if the connection already sends X-API-Key; no key yet: call "
               "tilla_free_key and pass its key here.",
    "series": "Comma-separated series names from tilla_inventory or tilla_search (e.g. 'eurusd_close,ust_10y'), or a "
              "pattern such as 'eurusd_*' or '*_close'. At most 200.",
    "layer": "'raw' (the sources' own values) or 'node' (our own Bitcoin node). Default raw.",
    "lane": "The bar size: 1min, 5min, 10min, 30min, hour, daily, weekly, monthly or quarterly. Times are UTC; an "
            "intraday bar labelled T covers (T-1, T].",
    "start": "First bar, UTC, inclusive: 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM[:SS]'. Leave out for the newest bars.",
    "end": "Last bar, UTC, inclusive: 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM[:SS]'. Leave out for up to now.",
    "limit": "Most rows in one answer (window: up to 50000). When the answer says more=true, call again with "
             "start = next_start.",
    "period": "Instead of start/end: 1d 7d 30d 2m 3m 6m 1y 2y 3y all - capped at your plan's history.",
    "markets": "Comma-separated market ids or symbols: 'eurusd,gbpusd' (with fields) or stock / coin symbols such as "
               "'AAPL,MSFT' or 'BTCUSDT' (see tilla_markets / tilla_search).",
    "fields": "With markets: which field of each, e.g. 'close' or 'open,close' -> eurusd_close, gbpusd_close.",
    "market": "One market id from tilla_markets, e.g. 'btc', 'nvda', 'eurusd', 'gold'.",
    "related": "true adds the connected markets (btc: its spot ETFs and the miners; a stock: its index and sector "
               "ETFs).",
    "tier": "Ignored (kept for older callers): every plan holds the same sample.",
    "at": "The boundary to read, UTC 'YYYY-MM-DD HH:MM' (or 'HH:MM' for today). Default: the minute that just closed.",
    "lanes": "Comma-separated lanes to include (e.g. '1min,hour'). Default: every lane that closed at that boundary.",
    "since": "UTC 'YYYY-MM-DD HH:MM:SS': every repaired value after this moment. Pass the answer's `until` next time.",
    "q": "What to find: a symbol, a name or a word - 'btc', 'AAPL', 'yield', 'etf', 'cpi'.",
    "kind": "The per-market table: stocks, coins, futures (and, for exports, funding or premium).",
    "fmt": "The file format: csv, ndjson or parquet. Default csv.",
    "scan_id": "The scan_id a tilla_scan run returned (kept 1 hour).",
    "scan_id_a": "The first scan_id (e.g. the file before a fix).",
    "scan_id_b": "The second scan_id (e.g. the file after a fix).",
    "check": "Only this check, e.g. 'gap', 'duplicate', 'frozen' (the names tilla_scan lists).",
    "column": "Only findings on this column.",
    "level": "'FAULT' (wrong data) or 'LOOK' (worth a look, may be fine).",
    "offset": "Skip this many findings (paging); the answer names the next offset.",
    "max_faults": "Pass only with at most this many faults. Default 0.",
    "max_looks": "Pass only with at most this many looks. Leave out for no limit.",
    "min_health_pct": "Pass only with a health score of at least this, 0-100, e.g. 95.",
    "data": "The file's own text (CSV, TSV, JSON or NDJSON). Use url instead for a large or binary file.",
    "url": "A public http(s) link to the file (CSV, TSV, JSON, Parquet, SQLite, .gz). Private and local addresses "
           "are refused.",
    "filename": "The file's name with its extension (e.g. 'prices.csv'), so the scan reads it in the right format.",
    ("tilla_search", "limit"): "Most results. Default 25.",
    ("tilla_scan_findings", "limit"): "Most findings in one answer. Default 50.",
    ("tilla_market", "limit"): "Most bars. Default 500.",
    ("tilla_export", "start"): "First day (or bar), UTC 'YYYY-MM-DD'; with kind and no markets: the one day (or "
                               "month 'YYYY-MM' on daily) whose whole table you want.",
    ("tilla_market", "layer"): "'raw', 'node' or 'all'. Default raw.",
    ("tilla_coverage", "kind"): "With markets: stocks, coins or futures.",
}


# ── MCP registration - only when the server actually runs ─────────────────────
TITLES = {
    "tilla_about": "About TILLA", "tilla_status": "Feed status", "tilla_tiers": "Plans and limits",
    "tilla_inventory": "Series this key holds", "tilla_window": "Bars in a time range",
    "tilla_latest": "Latest bar", "tilla_usage": "Plan and budget", "tilla_markets": "Every market",
    "tilla_market": "One whole market", "tilla_sample": "Free sample of a plan", "tilla_health": "Is every lane current",
    "tilla_docs": "The API manual", "tilla_tick": "Everything that just closed",
    "tilla_changes": "Corrections since a time",
    "tilla_free_key": "Get a free API key", "tilla_scan": "TILLA Scan - check any data set",
    "tilla_search": "Find any series or symbol", "tilla_coverage": "History and freshness",
    "tilla_export": "A download link for a slice", "tilla_scan_findings": "Every finding of a scan",
    "tilla_scan_validate": "Does the data meet my rules", "tilla_scan_compare": "Compare two scans",
}


def _flag_errors(fn):
    """AN ERROR IS AN ERROR (2026-11-04, the audit): a refused call (no key, wrong key, outside the plan, a budget,
    the API unreachable) came back as a normal result with isError false, so an agent could read 'no key' as an
    empty answer. The same structured message now raises ToolError - the client sees isError true."""
    import functools

    @functools.wraps(fn)
    def wrapped(*a, **k):
        out = fn(*a, **k)
        if isinstance(out, dict) and out.get("error") in ("unauthorized", "forbidden", "rate_limited",
                                                          "http_error", "unreachable", "no_api_key", "bad_request",
                                                          "bad_url", "too_big", "fetch_failed", "busy",
                                                          "scan_failed", "scan_timeout", "hosted_only"):
            from mcp.server.fastmcp.exceptions import ToolError
            raise ToolError(json.dumps(out))
        return out
    return wrapped


def build(hosted: bool = False):
    global _MCP, HOSTED
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    kw = {}
    if hosted:
        # Stateless: every request stands alone and carries its own key. Only our own name (through the tunnel)
        # and localhost may reach it - DNS-rebinding protection stays on.
        from mcp.server.transport_security import TransportSecuritySettings
        # log_level WARNING: no per-request access line, which would print a ?key= in plain text (the API logs
        # every call itself).
        kw = dict(stateless_http=True, log_level="WARNING", transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["mcp.tillacrypto.com", "127.0.0.1:*", "localhost:*"],
            allowed_origins=["https://mcp.tillacrypto.com", "http://127.0.0.1:*", "http://localhost:*"]))
    mcp = FastMCP("tilla", host=os.environ.get("TILLA_MCP_HOST", "127.0.0.1"),
                  port=int(os.environ.get("TILLA_MCP_PORT", "8971")), instructions=INSTRUCTIONS, **kw)
    _MCP, HOSTED = mcp, hosted
    for fn in TOOLS:
        # Every tool only reads from the TILLA API: read-only, never destructive, safe to repeat, and it reaches
        # one outside service (the API), so openWorld.
        ro = fn.__name__ != "tilla_free_key"          # the free key MAKES a key: not read-only, not idempotent
        mcp.tool(title=TITLES[fn.__name__],
                 annotations=ToolAnnotations(title=TITLES[fn.__name__], readOnlyHint=ro, destructiveHint=False,
                                             idempotentHint=ro, openWorldHint=True))(_flag_errors(fn))
    # R753 (the final audit: "the tool inputs carry titles only"): every input of every tool is described in its
    # schema, so an agent knows each argument without reading the docstring
    for t in mcp._tool_manager.list_tools():
        for p, v in ((t.parameters or {}).get("properties") or {}).items():
            d = PARAM_DOC.get((t.name, p)) or PARAM_DOC.get(p)
            if d:
                v["description"] = d

    @mcp.resource("tilla://about")
    def about_resource() -> str:
        """What TILLA is, for an agent's context."""
        return json.dumps(tilla_about(), indent=2)

    @mcp.resource("tilla://tiers")
    def tiers_resource() -> str:
        """The live plan catalog as JSON."""
        return json.dumps(tilla_tiers(), indent=2)
    return mcp


def main() -> None:
    transport = os.environ.get("TILLA_MCP_TRANSPORT", "stdio").lower()
    hosted = transport in ("http", "streamable-http", "streamable_http")
    mcp = build(hosted)
    if hosted:
        # A PERSON WHO OPENS THE ADDRESS IN A BROWSER GETS THE DOCS, NOT RAW JSON-RPC (2026-11-04, the operator:
        # "get rid of all these straggling pages"). Only a plain browser page view is redirected (GET, accepts
        # text/html, not text/event-stream); every MCP client request passes through untouched.
        import uvicorn
        inner = mcp.streamable_http_app()

        async def app(scope, receive, send):
            if scope.get("type") == "http" and scope.get("method") == "GET":
                acc = dict(scope.get("headers") or []).get(b"accept", b"").decode("latin-1").lower()
                if "text/html" in acc and "text/event-stream" not in acc:
                    await send({"type": "http.response.start", "status": 302,
                                "headers": [(b"location", b"https://tillacrypto.com/docs"),
                                            (b"cache-control", b"no-store")]})
                    await send({"type": "http.response.body", "body": b""})
                    return
            await inner(scope, receive, send)

        uvicorn.run(app, host=mcp.settings.host, port=mcp.settings.port, log_level=mcp.settings.log_level.lower())
    else:
        mcp.run()  # stdio - the default for local agents


if __name__ == "__main__":
    if len(sys.argv) in (3, 4) and sys.argv[1] == "--scan-worker":
        _scan_worker(sys.argv[2], sys.argv[3] if len(sys.argv) == 4 else "free")
    else:
        main()
