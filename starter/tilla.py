#!/usr/bin/env python3
"""TILLA - the Python client and download tool (one file, the standard library only).

    pip install nothing. Put your key in .env (TILLA_API_KEY=tk_live_...) or pass --key.

    python tilla.py plan                                   your plan, its history, what it may download
    python tilla.py download --format sqlite --days 2026-11-23..2026-11-29 --out data
                                                           EVERYTHING of those days: every named series, every stock,
                                                           ETF, coin and future, the node (or --start / --end)
    python tilla.py download --format parquet              Pro / Max: every monthly file the plan holds
    python tilla.py download --format csv --only crypto --days ...   one part: crypto | stocks | fx | macro | node
    python tilla.py download --format parquet --markets AAPL,MSFT --cadence 1min,daily
    python tilla.py follow --out data                      resume to now, then tick with TILLA every minute
    python tilla.py search btc                             find any series or symbol
    python tilla.py coverage --series eurusd_close         first and newest bar of a series or symbol

WHERE IT LANDS - one file per cadence, like TILLA's own stores
    SQLite: data\\1min.db 5min.db 10min.db 30min.db hour.db daily.db weekly.db monthly.db quarterly.db; each holds every
    table of that cadence: raw_<cadence> (every named series), node_<cadence>, stocks_<cadence>, coins_<cadence>,
    futures_5min, funding_hour, premium_hour. --layout one puts everything in data\\tilla.db.
    CSV / Parquet: data\\<cadence>\\<table>.csv | .parquet (Parquet bars as the API's own pages, <table>_partNNN).

HOW A DOWNLOAD IS MADE
    A date range (--days / --start --end / --months): the named lanes by /v1/<plan>/resume/<layer>/<lane>, and every
    symbol of every market kind by /v1/<plan>/bars/<lane>, 200 symbols a call (the lane's own markets: 1min / hour =
    the 2,324 stocks & ETFs and 150 coins TILLA keeps at those cadences; daily = every market). If the plan's daily row
    limit is reached it stops cleanly; the same command later carries on (data\\.tilla_progress.json).
    Pro and Max with no range: the ready monthly files (Parquet, gzip CSV or SQLite), straight from /v1/<plan>/files,
    resumed if a download breaks, every file's size checked.
    Every timestamp is UTC; a bar labelled T covers (T-1, T]. Your plan's history is the floor: a start before it is
    clipped and the API says so.

FOLLOW
    Fills everything since your last bar (the resume) INTO THE SAME CADENCE FILES, then asks /v1/<plan>/tick each
    minute (and each lane's own boundary) and stores every closed bar. Each line printed says how many seconds after
    the bar's close it reached you; every tick's timing is kept in data\\follow.db (tick_lag, late_fill). Corrections
    TILLA makes later (/changes) are applied every 10 minutes. Ctrl-C stops it; run it again and it carries on.
"""
import argparse
import csv
import gzip
import io
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API = os.environ.get("TILLA_URL", "https://api.tillacrypto.com").rstrip("/")
UA = "tilla-python/1.0"
FMT = {"parquet": ("parquet", ".parquet"), "csv": ("csv", ".csv.gz"), "sqlite": ("db", ".db")}
# --only -> the download files' names / the named tables' prefixes
PARTS = {"crypto": ({"coins", "crypto", "futures", "funding", "premium"}, ("crypto_", "binance_")),
         "stocks": ({"stocks", "stock_shares"}, ("equities_", "alpaca_")),
         "fx": ({"fx"}, ("forex_",)),
         "macro": ({"macro", "global"}, ("macro_", "universe_")),
         "node": ({"node", "blocks", "transactions", "cardano_epochs"}, ("block_",))}
STEP = {"1min": 60, "5min": 300, "10min": 600, "30min": 1800, "hour": 3600}


def _env_key():
    for p in (".env", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
        try:
            for ln in open(p, encoding="utf-8"):
                if ln.strip().startswith("TILLA_API_KEY=") and ln.split("=", 1)[1].strip():
                    return ln.split("=", 1)[1].strip()          # a blank line in .env never hides TILLA_API_KEY
        except OSError:
            continue
    return os.environ.get("TILLA_API_KEY", "")


class TillaError(Exception):
    def __init__(self, status, body):
        self.status, self.body = status, body
        msg = body.get("error") if isinstance(body, dict) else str(body)[:200]
        super().__init__("HTTP %s: %s" % (status, msg))


class Tilla:
    """The API in one class. Every method returns the API's own JSON (a dict); errors raise TillaError with the API's
    message, which always says what to do. 429 (a rate limit) is waited out and asked again."""

    def __init__(self, key=None, url=API, timeout=120):
        self.key, self.url, self.timeout = (key or _env_key()).strip(), url.rstrip("/"), timeout
        self._tier = None

    # -- plumbing -----------------------------------------------------------------------------------------------
    def _req(self, path, params=None, raw=False, method="GET", headers=None):
        q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        u = self.url + path + ("?" + urllib.parse.urlencode(q) if q else "")
        h = {"User-Agent": UA, "Accept-Encoding": "gzip"}
        if self.key:
            h["X-API-Key"] = self.key
        h.update(headers or {})
        for attempt in range(6):
            try:
                r = urllib.request.urlopen(urllib.request.Request(u, headers=h, method=method,
                                                                  data=b"{}" if method == "POST" else None),
                                           timeout=self.timeout)
                if raw:
                    return r
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                return json.loads(b.decode("utf-8"))
            except urllib.error.HTTPError as e:
                body = e.read()
                try:
                    body = json.loads(body.decode("utf-8"))
                except Exception:                            # noqa: BLE001
                    body = {"error": body[:300].decode("utf-8", "replace")}
                if e.code == 429 and attempt < 5:
                    time.sleep(min(int(e.headers.get("Retry-After") or 5), 65))
                    continue
                raise TillaError(e.code, body)
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 5:
                    raise
                time.sleep(2 + 3 * attempt)

    @property
    def tier(self):
        if self._tier is None:
            self._tier = self.usage()["tier"]
        return self._tier

    # -- the calls ----------------------------------------------------------------------------------------------
    def usage(self):
        return self._req("/v1/usage")

    def tiers(self):
        return self._req("/v1/tiers")

    def inventory(self, layer=None, lane=None):
        return self._req("/v1/inventory", {"layer": layer, "lane": lane})

    def search(self, q, limit=25):
        return self._req("/v1/search", {"q": q, "limit": limit})

    def coverage(self, series=None, markets=None, kind=None):
        return self._req("/v1/coverage", {"series": series, "markets": markets, "kind": kind})

    def window(self, series, lane="1min", layer="raw", start=None, end=None, limit=None):
        return self._req("/v1/%s/%s/%s" % (self.tier, layer, lane),
                         {"series": series, "start": start, "end": end, "limit": limit})

    def bars(self, markets, lane="1min", kind=None, start=None, end=None, limit=None):
        return self._req("/v1/%s/bars/%s" % (self.tier, lane),
                         {"markets": markets, "kind": kind, "start": start, "end": end, "limit": limit})

    def tick(self, at=None, lanes=None, wait=0):
        return self._req("/v1/%s/tick" % self.tier, {"at": at, "lanes": lanes, "wait": wait or None})

    def changes(self, since):
        return self._req("/v1/%s/changes" % self.tier, {"since": since})

    def files(self, fmt="parquet"):
        return self._req("/v1/%s/files" % self.tier, {"format": fmt})

    def scan(self):
        return self._req("/v1/scan_ticket", method="POST")


# -- downloading ----------------------------------------------------------------------------------------------------
def _save(resp, path, expect=None):
    """Stream a response to `path` (written beside, then moved in). -> bytes."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp, n = path + ".part", 0
    # a proxy on the way may gzip the answer: the file on disk is always the real file, never the wrapper
    src = gzip.GzipFile(fileobj=resp) if (resp.headers.get("Content-Encoding") or "").lower() == "gzip" else resp
    with open(tmp, "wb") as f:
        while True:
            b = src.read(1 << 20)
            if not b:
                break
            f.write(b)
            n += len(b)
    if expect is not None and n != expect:
        raise RuntimeError("%s: %d bytes, the API listed %d - run the download again (it resumes)" % (path, n, expect))
    os.replace(tmp, path)
    return n


def _months_of(days):
    a, b = days
    d, out = datetime.strptime(a, "%Y-%m-%d"), set()
    while d.strftime("%Y-%m-%d") <= b:
        out.add(d.strftime("%Y-%m"))
        d += timedelta(days=1)
    return out


def download(t, a):
    plan = t.usage()
    tier = plan["tier"]
    out = os.path.abspath(a.out)
    want_c = {c.strip() for c in (a.cadence or "").split(",") if c.strip()}
    only = PARTS.get(a.only) if a.only else None
    months = {m.strip() for m in (a.months or "").split(",") if m.strip()}
    days = tuple(a.days.split("..")) if a.days else None
    fmt_api, ext = FMT[a.format]
    t0, total, nfiles = time.time(), 0, 0
    print("PLAN %s - history %s days%s" % (tier, plan.get("history_days") or "all (the whole set)",
                                           "" if tier in ("pro", "max") else " - named lanes by stream, symbols by --markets"))
    if tier in ("pro", "max") and not days and not a.markets:
        lst = t.files(fmt_api)
        sel = [f for f in lst["list"] if (not want_c or f["cadence"] in want_c or
                                           (f["cadence"] == "1hour" and "hour" in want_c))
               and (not only or f["name"] in only[0]) and (not months or f["month"] in months)]
        print("FILES %d of %d listed, %.1f GB" % (len(sel), lst["files"], sum(f["bytes"] for f in sel) / 1e9))
        for f in sel:
            p = os.path.join(out, a.format, f["cadence"], f["month"], f["name"] + ext)
            if os.path.exists(p) and os.path.getsize(p) == f["bytes"]:
                continue                                     # already here, whole: a re-run carries on
            r = t._req(urllib.parse.urlparse(f["url"]).path, raw=True,
                       headers={"Accept-Encoding": "identity"})     # the files are compressed already
            total += _save(r, p, f["bytes"])
            nfiles += 1
            if nfiles % 25 == 0:
                print("  %d files, %.2f GB, %.1f MB/s" % (nfiles, total / 1e9, total / 1e6 / max(time.time() - t0, .1)),
                      flush=True)
    elif not a.markets:                                     # --markets alone = only those symbols' bars
        floor = None if plan.get("history_days") is None else \
            (datetime.now(timezone.utc) - timedelta(days=int(plan["history_days"]))).strftime("%Y-%m-%d")
        since, end = (days[0], days[1] + " 23:59:59") if days else (None, None)
        if months and not days:
            ms = sorted(months)
            since, end = ms[0] + "-01", _month_end(ms[-1])
        inv = t.inventory()
        for layer, lanes in (inv.get("lanes") or {}).items():
            for lane in lanes:
                if want_c and lane not in want_c:
                    continue
                table = "%s_%s" % (layer, lane)
                if only:
                    tabs = t.inventory(layer, lane).get("tables") or {}
                    names = sorted(s for tb, ss in tabs.items() if tb.startswith(only[1]) for s in ss)
                    if layer == "node" and a.only == "node":
                        names = sorted(s for ss in tabs.values() for s in ss)
                    if not names:
                        continue
                    for i in range(0, len(names), 80):       # the export route takes the names; 80 a request
                        p = _dest(out, a.format, lane, table, i // 80 if a.format != "sqlite" else None)
                        r = t._req("/v1/%s/export/%s/%s" % (tier, layer, lane), {"series": ",".join(names[i:i + 80]),
                                   "start": since or floor, "end": end, "format": _stream_fmt(a.format)}, raw=True)
                        total += _store(r, p, a.format, table)
                        nfiles += 1
                    continue
                p = _dest(out, a.format, lane, table)
                r = t._req("/v1/%s/resume/%s/%s" % (tier, layer, lane),
                           {"since": since, "end": end, "format": _stream_fmt(a.format)}, raw=True)
                total += _store(r, p, a.format, table)
                nfiles += 1
                print("  %-12s -> %s" % (table, os.path.relpath(p, out)), flush=True)
        # EVERY MARKET TOO (R746, his word: "a week of everything we offer"): every stock / ETF, coin, future, funding
        # and premium symbol of the window, 200 symbols a call, into the same cadence files
        if days or months:
            got = _markets_all(t, a, out, (since, end), want_c)
            total += got[0]
            nfiles += got[1]
    if a.markets:
        lanes = sorted(want_c) if want_c else ["1min", "hour", "daily"]
        for lane in lanes:
            if a.format == "parquet":                       # Parquet comes from the API itself, page by page
                n = _bars_parquet(t, a, lane, days, os.path.join(out, lane))
                if n is not None:
                    total += n[0]
                    nfiles += n[1]
                    print("  bars %s  %d file(s), %.1f MB" % (lane, n[1], n[0] / 1e6), flush=True)
                continue
            rows = _bars_all(t, a.markets, lane, a.kind, days)
            if rows is None:
                continue
            table = "%s_%s" % (a.kind or "bars", lane)
            p = _dest(out, a.format, lane, table)
            total += _append_rows(p, a.format, table, rows["fields"], rows["data"])
            nfiles += 1
            print("  bars %s  %d rows" % (lane, len(rows["data"])), flush=True)
    s = time.time() - t0
    print("DONE  %d files, %.2f GB in %.0f s (%.1f MB/s) -> %s" % (nfiles, total / 1e9, s, total / 1e6 / max(s, .1), out))


# -- the layout: ONE FILE PER CADENCE, like TILLA's own stores (R746, his word) --------------------------------------
# SQLite: <out>\1min.db, 5min.db, 10min.db, 30min.db, hour.db, daily.db, weekly.db, monthly.db, quarterly.db - each
# holds every table of its cadence: raw_<lane> (every named series), node_<lane>, stocks_<lane>, coins_<lane>,
# futures_5min, funding_hour, premium_hour. CSV / Parquet hold one table a file: <out>\<cadence>\<table>.csv|.parquet
# (Parquet bars come as the API's own pages: <table>_partNNN.parquet).
KIND_LANES = {"stocks": ("1min", "hour", "daily"), "coins": ("1min", "hour", "daily"), "futures": ("5min",),
              "funding": ("hour",), "premium": ("hour",)}
KIND_ONLY = {"crypto": {"coins", "futures", "funding", "premium"}, "stocks": {"stocks"}}


_LAYOUT = ["split"]                                          # set by --layout (main)


def _dest(out, fmt, lane, table, part=None):
    if fmt == "sqlite":
        return os.path.join(out, "tilla.db" if _LAYOUT[0] == "one" else lane + ".db")
    return os.path.join(out, lane, table + ("" if part is None else "_part%03d" % part) + _ext(fmt))


def _markets_all(t, a, out, window, want_c):
    """Every symbol of every market kind over the window, 200 a call (the bars route's limit), paged by next_start,
    into the cadence files. A plan's daily row limit stops it cleanly; the same command later carries on (the batches
    already whole are kept in <out>\\.tilla_progress.json for this window). -> (bytes, files)"""
    start, end = window
    prog_p = os.path.join(out, ".tilla_progress.json")
    sig = "%s|%s|%s" % (a.format, start, end)
    try:
        prog = json.load(open(prog_p, encoding="utf-8"))
        done = set(prog.get("done", [])) if prog.get("window") == sig else set()
    except (OSError, ValueError):
        done = set()
    nbytes, nfiles = 0, 0
    kinds = [k for k in KIND_LANES if not a.only or k in KIND_ONLY.get(a.only, set())]
    for kind in kinds:
        for lane in KIND_LANES[kind]:
            if want_c and lane not in want_c:
                continue
            # the lane's OWN markets (1min / hour = the 2,324 stocks & ETFs and 150 coins; daily = every market)
            syms = t._req("/v1/markets", {"symbols": kind, "lane": lane}).get("symbols") or []
            table, rows_n, t0 = "%s_%s" % (kind, lane), 0, time.time()
            part = len([f for f in os.listdir(os.path.join(out, lane))
                        if f.startswith(table + "_part")]) if a.format == "parquet" and os.path.isdir(
                os.path.join(out, lane)) else 0
            for i in range(0, len(syms), 200):
                key = "%s|%s|%d" % (kind, lane, i)
                if key in done:
                    continue
                batch, s = ",".join(syms[i:i + 200]), start
                try:
                    while True:
                        if a.format == "parquet":
                            r = t._req("/v1/%s/bars/%s" % (t.tier, lane), {"markets": batch, "kind": kind, "start": s,
                                       "end": end, "limit": 50000, "format": "parquet"}, raw=True,
                                       headers={"Accept-Encoding": "identity"})
                            more, nxt = r.headers.get("X-More") in ("1", "true"), r.headers.get("X-Next-Start")
                            nbytes += _save(r, _dest(out, "parquet", lane, table, part))
                            part += 1
                            nfiles += 1
                        else:
                            j = t.bars(batch, lane, kind, s, end, limit=50000)
                            data = j.get("data") or []
                            if data:
                                p = _dest(out, a.format, lane, table)
                                nbytes += _append_rows(p, a.format, table, j.get("fields") or [], data)
                                rows_n += len(data)
                            more, nxt = j.get("more"), j.get("next_start")
                        if not more or not nxt:
                            break
                        s = nxt
                except TillaError as e:
                    if e.status == 429:
                        print("  STOPPED at %s %s: your plan's daily limit is reached (%s). Run the same command "
                              "again after 00:00 UTC - it carries on from here." % (kind, lane, e), flush=True)
                        json.dump({"window": sig, "done": sorted(done)}, open(prog_p, "w", encoding="utf-8"))
                        return nbytes, nfiles
                    if e.status in (400, 404):                 # one refused batch: say so, carry on with the next
                        print("  %s %s symbols %d-%d: %s" % (kind, lane, i + 1, i + 200, e), flush=True)
                        continue
                    raise
                done.add(key)
                json.dump({"window": sig, "done": sorted(done)}, open(prog_p, "w", encoding="utf-8"))
            print("  %-12s %5d symbols%s  %.0f s" % (table, len(syms), "" if a.format == "parquet" else
                                                   ", %d rows" % rows_n, time.time() - t0), flush=True)
    return nbytes, nfiles


def _append_rows(path, fmt, table, fields, rows):
    """Bars rows (timestamp, sym, fields...) added to a cadence file: SQLite table (one row per sym + bar) or a CSV
    that grows (the header once). -> the file's size."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    cols = ["timestamp", "sym"] + [f for f in fields if f not in ("timestamp", "sym")]
    if fmt == "sqlite":
        con = sqlite3.connect(path)
        con.execute('CREATE TABLE IF NOT EXISTS "%s" (%s, PRIMARY KEY (sym, timestamp))' % (
            table, ", ".join('"%s"%s' % (c, " TEXT" if c in ("timestamp", "sym") else " REAL") for c in cols)))
        con.executemany('INSERT OR REPLACE INTO "%s" VALUES (%s)' % (table, ",".join("?" * len(cols))), rows)
        con.commit()
        con.close()
    else:
        new = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(cols)
            w.writerows(rows)
    return os.path.getsize(path)


def _month_end(m):
    d = datetime.strptime(m + "-01", "%Y-%m-%d") + timedelta(days=32)
    return (d.replace(day=1) - timedelta(days=1)).strftime("%Y-%m-%d 23:59:59")


def _ext(fmt):
    return {"parquet": ".parquet", "csv": ".csv", "sqlite": ".db"}[fmt]


def _stream_fmt(fmt):
    return "csv" if fmt in ("csv", "sqlite") else "parquet"


def _store(resp, path, fmt, table):
    """A streamed lane to its file: parquet / csv as they come; sqlite = the csv loaded into one table."""
    if fmt != "sqlite":
        return _save(resp, path)
    tmp = path + ".csv.part"
    n = _save(resp, tmp)
    with open(tmp, newline="", encoding="utf-8") as f:
        rd = csv.reader(f)
        head = next(rd, None)
        if head:
            _write_rows(path, "sqlite", table, head[1:], ([r[0]] + [_num(x) for x in r[1:]] for r in rd),
                        key="timestamp")
    os.remove(tmp)
    return n


def _num(x):
    """A CSV cell as SQLite should hold it: empty -> NULL, a number -> REAL (R746: a download stored numbers as text)."""
    if x == "" or x is None:
        return None
    try:
        return float(x)
    except ValueError:
        return x


def _write_rows(path, fmt, table, fields, rows, key=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # rows stream through (never a list): a 1-minute lane of a long plan is millions of rows x hundreds of series
    if fmt == "sqlite":
        con = sqlite3.connect(path)
        cols = (["timestamp"] if key else ["timestamp", "sym"]) + [f for f in fields if f not in ("timestamp", "sym")]
        con.execute('CREATE TABLE IF NOT EXISTS "%s" (%s, PRIMARY KEY (%s))' % (
            table, ", ".join('"%s"%s' % (c, " TEXT" if c in ("timestamp", "sym") else " REAL") for c in cols),
            "timestamp" if key else "sym, timestamp"))
        con.executemany('INSERT OR REPLACE INTO "%s" VALUES (%s)' % (table, ",".join("?" * len(cols))), rows)
        con.commit()
        con.close()
    else:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["timestamp", "sym"] + [x for x in fields if x not in ("timestamp", "sym")])
            w.writerows(rows)
    return os.path.getsize(path)


def _bars_parquet(t, a, lane, days, folder):
    """The asked symbols' bars on one lane as the API's own Parquet, one file per page. -> (bytes, files) or None."""
    start, end = (days[0], days[1] + " 23:59:59") if days else (None, None)
    nbytes, nfiles = 0, 0
    while True:
        try:
            r = t._req("/v1/%s/bars/%s" % (t.tier, lane), {"markets": a.markets, "kind": a.kind, "start": start,
                       "end": end, "limit": 50000, "format": "parquet"}, raw=True, headers={"Accept-Encoding": "identity"})
        except TillaError as e:
            if e.status in (400, 404):
                print("  bars %s: %s" % (lane, e))
                return None
            raise
        nbytes += _save(r, os.path.join(folder, "bars_%s_part%03d.parquet" % (lane, nfiles)))
        nfiles += 1
        if r.headers.get("X-More") not in ("1", "true") or not r.headers.get("X-Next-Start"):
            return nbytes, nfiles
        start = r.headers["X-Next-Start"]


def _bars_all(t, markets, lane, kind, days):
    """Every bar of the asked symbols on one lane, paged (more / next_start)."""
    start, end = (days[0], days[1] + " 23:59:59") if days else (None, None)
    out, fields = [], None
    while True:
        try:
            j = t.bars(markets, lane, kind, start, end, limit=50000)
        except TillaError as e:
            if e.status in (400, 404):
                print("  bars %s: %s" % (lane, e))
                return None
            raise
        fields = fields or j.get("fields")
        out += j.get("data") or []
        if not j.get("more") or not j.get("next_start"):
            break
        start = j["next_start"]
    return {"fields": fields or [], "data": out}


# -- following ------------------------------------------------------------------------------------------------------
def follow(t, a):
    """Resume to now, then tick with TILLA: every closed bar into the cadence files, the lag behind each bar printed."""
    os.makedirs(a.out, exist_ok=True)
    # THE SAME FILES AS THE DOWNLOAD (R746, his word): each lane's bars go to <out>\<cadence>.db, table <layer>_<lane>
    # (raw_1min in 1min.db ...), so follow carries on from the newest bar a download left; its own records (meta,
    # tick_lag, late_fill) live in <out>\follow.db. --layout one = everything in <out>\tilla.db.
    one = getattr(a, "layout", "split") == "one"
    db_path = os.path.join(a.out, "tilla.db" if one else "follow.db")
    db = sqlite3.connect(db_path)
    cons = {}

    def con(lk):
        if one:
            return db
        lane = lk.split("/")[-1]
        if lane not in cons:
            cons[lane] = sqlite3.connect(os.path.join(a.out, lane + ".db"))
        return cons[lane]

    def commit():
        db.commit()
        for c in cons.values():
            c.commit()
    db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    # every tick's timing is kept: which bar of which lane landed, and how many seconds after its close
    db.execute("CREATE TABLE IF NOT EXISTS tick_lag (at TEXT, lane TEXT, bar TEXT, complete INTEGER, lag_s REAL, "
               "values_n INTEGER, PRIMARY KEY (at, lane))")
    start = a.days.split("..")[0] if getattr(a, "days", None) else None     # --days 2026-11-23.. resumes from that day
    tier = t.tier
    print("FOLLOW  plan %s -> %s" % (tier, os.path.abspath(a.out if not one else db_path)))

    def put(lane_key, label, series, values, exact=False):
        # Only the columns given change; the rest of the row stays (R738: a whole-row replace emptied every other
        # column when a tick or a correction carried part of a row). A tick's empty value never erases a stored one;
        # a correction (exact) is written as the API gives it.
        tb, c = lane_key.replace("/", "_"), con(lane_key)
        have = {r[1] for r in c.execute('PRAGMA table_info("%s")' % tb)}
        if not have:
            c.execute('CREATE TABLE "%s" (timestamp TEXT PRIMARY KEY)' % tb)
            have = {"timestamp"}
        for s in series:
            if s not in have:
                c.execute('ALTER TABLE "%s" ADD COLUMN "%s" REAL' % (tb, s))
        if not series:
            return
        cols = ['"%s"' % s for s in series]
        upd = ", ".join(("%s=excluded.%s" if exact else "%s=COALESCE(excluded.%s, %s)") % ((c, c) if exact else (c, c, c))
                        for c in cols)
        c.execute('INSERT INTO "%s" (timestamp, %s) VALUES (?, %s) ON CONFLICT(timestamp) DO UPDATE SET %s' % (
            tb, ", ".join(cols), ",".join("?" * len(series)), upd), [label] + list(values))

    def newest(lk):
        try:
            return con(lk).execute('SELECT max(timestamp) FROM "%s"' % lk.replace("/", "_")).fetchone()[0]
        except sqlite3.OperationalError:
            return None

    def pull(layer, lane, since):
        """Every bar of one lane from `since` (that bar included) to now, as the API holds it now."""
        r = t._req("/v1/%s/resume/%s/%s" % (tier, layer, lane), {"since": since, "format": "csv"}, raw=True)
        text = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            text = gzip.decompress(text)
        rd = csv.reader(io.StringIO(text.decode("utf-8")))
        head = next(rd, None)
        n = 0
        for row in rd:
            put("%s/%s" % (layer, lane), row[0], head[1:], [None if x == "" else float(x) for x in row[1:]])
            n += 1
        commit()
        return n

    def empties(lk, bar, ser):
        row = con(lk).execute('SELECT %s FROM "%s" WHERE timestamp=?' % (", ".join('"%s"' % s for s in ser),
                                                                         lk.replace("/", "_")), (bar,)).fetchone()
        return None if row is None else sum(v is None for v in row)

    # 1. THE RESUME: every lane from its newest stored bar (a new file starts one hour back, or at --days)
    def resume():
        inv = t.inventory()
        for layer, lanes in (inv.get("lanes") or {}).items():
            for lane in lanes:
                if lane not in STEP:
                    continue
                lk = "%s/%s" % (layer, lane)
                last = newest(lk)
                since = last or start or (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
                n = pull(layer, lane, since)
                print("  RESUME %s/%s  %d bars since %s" % (layer, lane, n, since[:16]), flush=True)
                top = newest(lk)
                if top:                              # the newest bar may still hold pending values: ask it 3 more times
                    cols = [r[1] for r in con(lk).execute('PRAGMA table_info("%s")' % lk.replace("/", "_"))
                            if r[1] != "timestamp"]
                    recheck[(lk, top)] = [cols, -1, 0, False]
    recheck = {}                                     # (lane, bar) -> [series, empties allowed, tries, wait for a newer bar]
    t0 = time.time()
    resume()
    print("RESUMED  every lane to now in %.1f s - ticking from the next minute" % (time.time() - t0), flush=True)
    # a bar the tick answered with values still PENDING (a venue a tick late) or not yet written is asked again on the
    # next minutes - "the next ask of this bar gets it" (the API's own rule); what lands late is kept in late_fill
    db.execute("CREATE TABLE IF NOT EXISTS late_fill (at TEXT, lane TEXT, bar TEXT, landed INTEGER, "
               "PRIMARY KEY (at, lane, bar))")
    behind = False                                   # a failed minute: the next minute resumes first, so no bar is lost
    # 2. THE TICK: each minute, every lane that closes at that boundary
    last_fix = time.time()
    since_fix = db.execute("SELECT v FROM meta WHERE k='changes_until'").fetchone()
    since_fix = since_fix[0] if since_fix else datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        while True:
            now = time.time()
            nxt = (int(now) // 60 + 1) * 60
            time.sleep(max(0.0, nxt - now + 1.0))                     # one second after the minute closes
            at = datetime.fromtimestamp(nxt, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            try:
                if behind:
                    resume()
                    behind = False
                late = []
                for (lk, rbar), (rser, floor, tries, need_next) in list(recheck.items()):
                    before = empties(lk, rbar, rser)
                    pull(*lk.split("/"), rbar)
                    after = empties(lk, rbar, rser)
                    if before is not None and after is not None and after < before:
                        late.append("%s %s +%d late" % (lk, rbar[11:16], before - after))
                        db.execute("INSERT OR REPLACE INTO late_fill VALUES (?,?,?,?)", (at, lk, rbar, before - after))
                    done = after is not None and after <= floor and (not need_next or
                                                                    (newest(lk) or "") > rbar)
                    if done or tries >= 3:
                        del recheck[(lk, rbar)]
                    else:
                        recheck[(lk, rbar)][2] += 1
                commit()
                j = t.tick(at=at, wait=25)
            except (TillaError, OSError) as e:                       # one failed minute never stops the follow
                print("TICK %s  failed: %s - next minute carries on (the resume refills it)" % (at[11:16], e),
                      flush=True)
                db.execute("INSERT OR REPLACE INTO tick_lag VALUES (?,?,?,?,?,?)", (at, "(failed)", None, 0, None, 0))
                db.commit()
                behind = True
                continue
            got = time.time()
            lanes = j.get("lanes") or {k: v for k, v in j.items() if isinstance(v, dict) and "/" in k}
            parts = []
            for lk, L in sorted(lanes.items()):
                bar, ser, val = L.get("bar"), L.get("series") or [], L.get("values") or []
                if bar and ser:
                    close = datetime.strptime(bar[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                    prev = newest(lk)
                    put(lk, bar, ser, val)
                    parts.append("%s %s %s%+.1fs" % (lk, bar[11:16], "" if L.get("complete") else "(forming) ",
                                                      got - close))
                    db.execute("INSERT OR REPLACE INTO tick_lag VALUES (?,?,?,?,?,?)",
                               (at, lk, bar[:19], 1 if L.get("complete") else 0, round(got - close, 2),
                                sum(v is not None for v in val)))
                    step = STEP.get(lk.split("/")[-1], 60)
                    if prev and prev[:19] < bar[:19] and close - datetime.strptime(prev[:19], "%Y-%m-%d %H:%M:%S") \
                            .replace(tzinfo=timezone.utc).timestamp() > step:
                        try:                                         # a bar between the last stored one and this one
                            n = pull(*lk.split("/"), prev)          # was never asked (a slow tick, the first minute)
                            parts.append("(%s since %s refilled: %d bars)" % (lk, prev[11:16], n))
                        except (TillaError, OSError):
                            behind = True
                    pend = (L.get("empty") or {}).get("pending") or 0
                    if pend or not L.get("complete"):
                        recheck[(lk, bar)] = [ser, len(ser) - len(val) + sum(v is None for v in val) - pend, 0,
                                              not L.get("complete")]
            commit()
            print("TICK %s  %s" % (at[11:], "  ".join(parts + late) or "nothing closed"), flush=True)
            if got - last_fix > 600:                                 # 3. CORRECTIONS every 10 minutes
                try:
                    c = t.changes(since_fix)
                except (TillaError, OSError) as e:
                    print("CHANGES  failed: %s - asked again next minute" % e, flush=True)
                    continue
                fixed = 0
                for lk, per in (c.get("lanes") or {}).items():          # {"raw/1min": {label: {series: value}}}
                    for lab, vals in per.items():
                        if vals:
                            put(lk, lab, list(vals), list(vals.values()), exact=True)
                            fixed += len(vals)
                if fixed:
                    print("CHANGES  %d corrected value(s) applied" % fixed, flush=True)
                since_fix = c.get("until") or since_fix
                db.execute("INSERT OR REPLACE INTO meta VALUES ('changes_until', ?)", (since_fix,))
                commit()
                last_fix = got
    except KeyboardInterrupt:
        commit()
        print("stopped - run `python tilla.py follow` again and it carries on from the newest bar")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("plan", "download", "follow", "search", "coverage"))
    ap.add_argument("words", nargs="*")
    ap.add_argument("--key")
    ap.add_argument("--out", default="tilla_data")
    ap.add_argument("--format", choices=sorted(FMT), default="parquet")
    ap.add_argument("--only", choices=sorted(PARTS))
    ap.add_argument("--months", help="2026-10,2026-11")
    ap.add_argument("--days", help="2026-11-20..2026-11-27 (or --start / --end)")
    ap.add_argument("--start", help="first UTC day, YYYY-MM-DD (with --end: the same as --days)")
    ap.add_argument("--end", help="last UTC day, YYYY-MM-DD")
    ap.add_argument("--layout", choices=("split", "one"), default="split",
                    help="split = one SQLite file per cadence (1min.db, 5min.db ... like TILLA's own stores); "
                         "one = everything in tilla.db")
    ap.add_argument("--cadence", help="1min,5min,hour,daily,...")
    ap.add_argument("--markets", help="AAPL,MSFT or btc,eth (with --kind coins)")
    ap.add_argument("--kind", choices=("stocks", "coins", "futures", "funding", "premium"))
    ap.add_argument("--series", help="for coverage")
    a = ap.parse_args(argv)
    if (a.start or a.end) and not a.days:                    # --start / --end = --days start..end (end: today)
        a.days = "%s..%s" % (a.start or a.end, a.end or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    _LAYOUT[0] = a.layout
    t = Tilla(a.key)
    if a.cmd in ("plan", "download", "follow") and not t.key:
        sys.exit("No key: put TILLA_API_KEY=tk_live_... in .env (a free one at https://tillacrypto.com) or pass --key")
    try:
        if a.cmd == "plan":
            u = t.usage()
            print(json.dumps({k: u.get(k) for k in ("tier", "history_days", "per_minute", "daily_quota", "today")},
                             indent=2))
        elif a.cmd == "download":
            download(t, a)
        elif a.cmd == "follow":
            follow(t, a)
        elif a.cmd == "search":
            print(json.dumps(t.search(" ".join(a.words) or "btc"), indent=2)[:6000])
        elif a.cmd == "coverage":
            print(json.dumps(t.coverage(a.series, a.markets, a.kind), indent=2))
    except TillaError as e:
        sys.exit(str(e) + ((" - " + e.body.get("hint")) if isinstance(e.body, dict) and e.body.get("hint") else ""))


if __name__ == "__main__":
    main()
