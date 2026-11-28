"""
TILLA MCP server — let any AI agent pull the TILLA data set directly.
=====================================================================
Wraps the TILLA data API (https://api.tillacrypto.com, /v1/*) as Model Context
Protocol tools. Once a user adds this server to their agent (Claude Desktop /
Claude Code / Cursor / any MCP client), the agent can query TILLA on its own —
no browser, no copy-paste.

Every tool maps to one route of the API; `TOOL_ROUTES` names it.

What it serves:
  133,784 datapoints - the source's own values and our own Bitcoin node - crypto spot and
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
    "TILLA serves 133,784 datapoints of raw market data and its own Bitcoin node on one UTC "
    "clock. Call `tilla_docs` to read the whole manual (every call and plan) in one go. `tilla_tick` returns every series the key holds for the minute just closed in one call, and `tilla_changes` every repaired cell. Use `tilla_status` to check the feed is live and `tilla_tiers` to see the plans. "
    "With a key: call `tilla_inventory` FIRST to get the exact series names the key holds "
    "(never invent a name), then `tilla_latest` for the newest bar or `tilla_window` for a "
    "range (page with the returned `next_start` while `more` is true). For a whole market at once - "
    "every BTC series plus its ETFs and miners, or one stock, pair or commodity - call `tilla_markets` "
    "for the ids and `tilla_market` with one. `tilla_usage` shows "
    "the key's budget. NO KEY? Call `tilla_free_key` - it returns a free key at once (no account) - then pass it as "
    "`api_key` to every tool. `tilla_scan` checks ANY data set for faults (free, no key): give it the data or a link."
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
        "what": "The sources' own values - 12,951 US stocks and ETFs, 524 coins, 78 coin futures, 68 FX pairs, "
                "indices, commodities, rates, macro and spot ETF flows - and blocks from our own Bitcoin node. Every value sits on a UTC bar labelled "
                "by the end of the period it covers; every bar is hashed as it lands.",
        "covers": ["crypto spot and derivatives (funding, open interest, long/short, options)",
                   "equities and ETFs", "FX", "commodity and index proxies", "rates and macro",
                   "sentiment and flows", "our own Bitcoin node (every plan)"],
        "empty_values": "A closed market carries its last real print; an open market with no print, "
                        "is empty and named - never invented.",
        "get_a_free_key": SIGNUP_URL,
        "docs": "https://tillacrypto.com/#docs",
        "openapi": "https://api.tillacrypto.com/openapi.json",   # R603: the public address, never the hosted server's internal base
        "tools": sorted(TOOL_ROUTES) + ["tilla_about", "tilla_free_key", "tilla_scan"],
        "connect": "Any MCP client: https://mcp.tillacrypto.com/mcp?key=YOUR_KEY (or send X-API-Key). No key yet? Call tilla_free_key.",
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


def tilla_free_key() -> dict:
    """Get a FREE TILLA API key right now - no account, no card (one per person per day). The free plan holds all
    133,784 datapoints (US stocks and ETFs, coins, futures, FX, rates, macro, our own Bitcoin node) with the last 30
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
            "free_plan": "all 133,784 datapoints, last 30 days, 100 requests a minute",
            "note": "Shown once. Keep it. Upgrade or rotate at https://tillacrypto.com"}


SCAN_MAX_TEXT = 5 * 1024 * 1024        # pasted data
SCAN_MAX_URL = 100 * 1024 * 1024       # a linked file
_SCAN_LOCK = None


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
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
    except Exception:  # noqa: BLE001
        return False
    return True


def tilla_scan(data: str | None = None, url: str | None = None, filename: str | None = None) -> dict:
    """TILLA Scan - a FREE data-quality check of ANY table, no key needed. Give `data` (the file's text: CSV, TSV or
    JSON, up to 5 MB) or `url` (a public link to a CSV, TSV, JSON, Parquet, SQLite or .gz file, up to 100 MB) and
    optionally `filename` (e.g. prices.csv - it tells the reader the format). It finds, per table and column: missing
    time steps, duplicate or out-of-order times, rows repeated whole, repeated ids, frozen values, impossible values
    (negative prices, high < low), values far outside the rest, empty cells, text in number columns. Each finding is a
    FAULT (wrong in any data set) or a LOOK (often a fault, sometimes real - check it). It is the same scanner as
    https://tillacrypto.com (TILLA Scan). The data is read, checked and deleted at once - never kept or logged."""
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
    if _SCAN_LOCK is None:
        _SCAN_LOCK = threading.Lock()
    name = os.path.basename(filename or (url or "").split("?")[0].rstrip("/")) or "data.csv"
    if "." not in name:
        name += ".csv"
    d = tempfile.mkdtemp(prefix="tilla_scan_")
    try:
        f = os.path.join(d, name)
        if data:
            b = data.encode("utf-8")
            if len(b) > SCAN_MAX_TEXT:
                return {"error": "too_big", "message": "Pasted data is limited to 5 MB - give a public `url` (100 MB)."}
            open(f, "wb").write(b)
        else:
            if not _public_url(url):
                return {"error": "bad_url", "message": "Only a public http(s) link can be scanned."}
            n = 0
            with httpx.Client(timeout=httpx.Timeout(60.0, connect=10.0), follow_redirects=False) as c:
                with c.stream("GET", url, headers={"User-Agent": "tilla-scan/1.0"}) as r:
                    if r.status_code >= 400:
                        return {"error": "fetch_failed", "message": "The link answered HTTP %d." % r.status_code}
                    with open(f, "wb") as fh:
                        for chunk in r.iter_bytes():
                            n += len(chunk)
                            if n > SCAN_MAX_URL:
                                return {"error": "too_big", "message": "Linked files are limited to 100 MB."}
                            fh.write(chunk)
        if not _SCAN_LOCK.acquire(timeout=120):
            return {"error": "busy", "message": "Another scan is running - try again in a minute."}
        try:
            t0 = time.perf_counter()
            p = subprocess.run([sys.executable, os.path.abspath(__file__), "--scan-worker", f], capture_output=True,
                               text=True, timeout=180, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        finally:
            _SCAN_LOCK.release()
        print("[call] scan %s %d bytes %.1fs" % (os.path.splitext(name)[1], os.path.getsize(f),
                                                 time.perf_counter() - t0), file=sys.stderr, flush=True)
        try:
            out = json.loads(p.stdout.strip().splitlines()[-1])
        except Exception:  # noqa: BLE001
            return {"error": "scan_failed", "message": (p.stderr or p.stdout or "no output")[-300:]}
        return out
    except subprocess.TimeoutExpired:
        return {"error": "scan_timeout", "message": "The scan took over 3 minutes - try a smaller file."}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _scan_worker(path: str) -> None:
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
            pg.set_input_files("#vyFile", path)
            until("VY_RUNS.length>0 || !!(document.querySelector('#vyOut .vy-ok')||{}).innerText", 150)
            run = pg.evaluate("VY_RUNS.length?VY_RUNS[VY_RUNS.length-1]:null")
            if run:
                fs = run.get("findings") or []
                res = {"file": run.get("file"), "kind": run.get("kind"), "seconds": run.get("secs"),
                       "tables": run.get("tables"), "rows": run.get("rows"), "cells": run.get("cells"),
                       "faults": run.get("faults"), "looks": run.get("looks"),
                       "verdict": ("%d fault(s) to fix" % run.get("faults")) if run.get("faults") else
                                  ("no faults; %d thing(s) to look at" % run.get("looks") if run.get("looks") else
                                   "clean: no faults, nothing to look at"),
                       "findings": fs[:60], "findings_total": len(fs),
                       "levels": {"FAULT": "wrong in any data set",
                                  "LOOK": "often a fault, sometimes real - check it against the source"},
                       "engine": "TILLA Scan (the same scanner as https://tillacrypto.com)"}
            else:
                res = {"message": pg.inner_text("#vyOut")[:500]}
        finally:
            b.close()
    print(json.dumps(res, default=str))


TOOL_ROUTES.update({"tilla_tick": ("GET", "/v1/{tier}/tick"), "tilla_changes": ("GET", "/v1/{tier}/changes")})
TOOL_ROUTES.update({"tilla_markets": ("GET", "/v1/markets"),
                    "tilla_market": ("GET", "/v1/{tier}/market/{subject}"),
                    "tilla_sample": ("GET", "/v1/sample/{name}"),
                    "tilla_health": ("GET", "/v1/health")})
TOOLS = (tilla_about, tilla_status, tilla_tiers, tilla_inventory, tilla_window, tilla_latest, tilla_usage,
         tilla_markets, tilla_market, tilla_sample, tilla_health, tilla_docs, tilla_tick,
         tilla_changes, tilla_free_key, tilla_scan)


# ── MCP registration - only when the server actually runs ─────────────────────
TITLES = {
    "tilla_about": "About TILLA", "tilla_status": "Feed status", "tilla_tiers": "Plans and limits",
    "tilla_inventory": "Series this key holds", "tilla_window": "Bars in a time range",
    "tilla_latest": "Latest bar", "tilla_usage": "Plan and budget", "tilla_markets": "Every market",
    "tilla_market": "One whole market", "tilla_sample": "Free sample of a plan", "tilla_health": "Is every lane current",
    "tilla_docs": "The API manual", "tilla_tick": "Everything that just closed",
    "tilla_changes": "Corrections since a time",
    "tilla_free_key": "Get a free API key", "tilla_scan": "TILLA Scan - check any data set",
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
    if len(sys.argv) == 3 and sys.argv[1] == "--scan-worker":
        _scan_worker(sys.argv[2])
    else:
        main()
