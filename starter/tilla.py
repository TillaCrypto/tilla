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
    python tilla.py follow --format parquet --out data     the same for Parquet (or csv) files
    python tilla.py dashboard                              the same box as follow (with no key: a DEMO on the clock)
    python tilla.py search btc                             find any series or symbol
    python tilla.py coverage --series eurusd_close         first and newest bar of a series or symbol
    python tilla.py scan prices.csv                        TILLA Scan: PASS / FAIL, exit 0 / 1 (2 = error) - for CI
    python tilla.py scan prices.csv --fail-on look --max-faults 0 --min-health 99.5 --report scan.json
    python tilla.py watch prices.csv --every 1h            scan each new version, print only what changed (--once: cron)

WHERE IT LANDS
    SQLite - one file per cadence, like TILLA's own stores: data\\1min.db 5min.db 10min.db 30min.db hour.db daily.db
    weekly.db monthly.db quarterly.db; each holds every table of that cadence: raw_<cadence> (every named series),
    node_<cadence>, stocks_<cadence>, coins_<cadence>, futures_5min, funding_hour, premium_hour. --layout one puts
    everything in data\\tilla.db.
    CSV / Parquet - one whole file per table per period: data\\<cadence>\\<table>\\<period>.parquet | .csv.gz
    (tables raw, node, stocks, coins, futures, funding, premium; the UTC day on 1min..hour, the month on daily, the
    year on weekly and slower). DuckDB / pandas / Polars / Spark read a folder as one table.

HOW A DOWNLOAD IS MADE
    A date range (--days / --start --end / --months): SQLite - the named lanes by /v1/<plan>/resume/<layer>/<lane>,
    every market by /v1/<plan>/bars/<lane>, 200 symbols a call. CSV / Parquet - each table's period as ONE file: the
    named lanes by the resume stream, every market table by /v1/<plan>/table/<lane>?kind=...&date=... (every symbol of
    the lane's own markets: 1min / hour = the 2,324 stocks & ETFs and 150 coins TILLA keeps at those cadences; daily =
    every market). If the plan's daily row limit is reached it stops cleanly; the same command later carries on.
    Pro and Max with no range: the whole history as the ready monthly files (Parquet, gzip CSV or SQLite), straight
    from /v1/<plan>/files into <out>\\archive\\<cadence>\\<YYYY-MM>\\<name>.<ext>, resumed if a download breaks, every
    file's size checked.
    Every timestamp is UTC; a bar labelled T covers (T-1, T]. Your plan's history is the floor: a start before it is
    clipped and the API says so.

FOLLOW
    Fills everything since your last bar (the resume - every lane, every stock, coin and future) INTO THE SAME
    CADENCE FILES and prints how long it took, then asks /v1/<plan>/tick each minute and draws the box: every lane
    owed at that minute, filled / owed, new, same, closed, notes, and how many seconds after the bar's close it reached
    you. SQLite: every closed bar is stored as it lands, the market tables every 5 minutes / hour / day, corrections
    (/changes) every 10 minutes; every tick's timing is kept in data\\follow.db. CSV / Parquet: settled bars are added
    each hour (a row there is never rewritten). Ctrl-C stops it; run it again and it carries on.
"""
import argparse
import calendar
import csv
import gzip
import io
import json
import os
import random
import sqlite3
import sys
import threading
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
STEP = {"1min": 60, "5min": 300, "10min": 600, "30min": 1800, "hour": 3600, "daily": 86400, "weekly": 7 * 86400,
        "monthly": 31 * 86400, "quarterly": 92 * 86400}   # monthly / quarterly: the longest such bar (a gap check)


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
                    if body[:2] == b"\x1f\x8b":                      # a refusal can come compressed too
                        body = gzip.decompress(body)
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

    def changes_bars(self, since):
        return self._req("/v1/%s/changes/bars" % self.tier, {"since": since})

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
            # THE MONTHLY ARCHIVE: TILLA's ready month files as they are built - one file per name (stocks,
            # coins, fx, crypto, macro, node ...) per cadence per month - under <out>\archive, beside the day files
            p = os.path.join(out, "archive", f["cadence"], f["month"], f["name"] + ext)
            if os.path.exists(p) and os.path.getsize(p) == f["bytes"]:
                continue                                     # already here, whole: a re-run carries on
            r = t._req(urllib.parse.urlparse(f["url"]).path, raw=True,
                       headers={"Accept-Encoding": "identity"})     # the files are compressed already
            total += _save(r, p, f["bytes"])
            nfiles += 1
            if nfiles % 25 == 0:
                print("  %d files, %.2f GB, %.1f MB/s" % (nfiles, total / 1e9, total / 1e6 / max(time.time() - t0, .1)),
                      flush=True)
    elif a.format != "sqlite" and (days or months) and not a.markets:
        # CSV / PARQUET: one whole file per table per period - <out>\<cadence>\<table>\<period>.<ext>
        if days:
            d0, d1 = (datetime.strptime(x, "%Y-%m-%d").date() for x in days)
        else:
            ms = sorted(months)
            d0 = datetime.strptime(ms[0] + "-01", "%Y-%m-%d").date()
            d1 = datetime.strptime(_month_end(ms[-1])[:10], "%Y-%m-%d").date()
        nf, nr, s = _sync_files(t, a, d0, d1)
        print("DONE  %d file(s), %s rows in %.0f s -> %s  (one file per table per %s)" % (
            nf, format(nr, ","), s, out, "day; month on daily, year on weekly and slower"))
        return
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
                    if tier not in ("free", "scan", "builder"):  # export is Pro and above; below, the whole lane follows
                        for i in range(0, len(names), 80):   # the export route takes the names; 80 a request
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
        # EVERY MARKET TOO: every stock / ETF, coin, future, funding and premium symbol of the window into the same
        # cadence files - one whole-table file per day from /v1/<plan>/table
        if days or months:
            d0 = datetime.strptime(since[:10], "%Y-%m-%d").date()
            d1 = datetime.strptime(end[:10], "%Y-%m-%d").date()
            got = _markets_by_day(t, a, out, d0, d1, want_c)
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


# -- the layout: ONE FILE PER CADENCE, like TILLA's own stores -------------------------------------------------------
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


def _markets_by_day(t, a, out, d0, d1, want_c):
    """SQLite downloads: every market table, period by period (the UTC day; the month on daily), as ONE
    whole-table file from /v1/<plan>/table, written into the cadence file's <kind>_<lane> table (a bar already held is
    written again, never twice). A plan's daily row limit stops it cleanly; the same command carries on (a day already
    held is asked again and written over, exactly). -> (bytes, files)"""
    nbytes = nfiles = 0
    kinds = [k for k in KIND_LANES if not a.only or k in KIND_ONLY.get(a.only, set())]
    for kind in kinds:
        for lane in KIND_LANES[kind]:
            if want_c and lane not in want_c:
                continue
            table, rows_n, t0 = "%s_%s" % (kind, lane), 0, time.time()
            for p in _periods(lane, d0, d1):
                try:
                    r = t._req("/v1/%s/table/%s" % (t.tier, lane), {"kind": kind, "date": p, "format": "csv"}, raw=True)
                    body = r.read()
                except TillaError as e:
                    if e.status == 429:
                        print("  STOPPED at %s %s: your plan's daily limit is reached (%s). Run the same command "
                              "again after 00:00 UTC - it carries on." % (table, p, e), flush=True)
                        return nbytes, nfiles
                    print("  %s %s: %s" % (table, p, e), flush=True)
                    continue
                if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                    body = gzip.decompress(body)
                rd = list(csv.reader(io.StringIO(body.decode("utf-8"))))
                if len(rd) < 2:
                    continue
                fields = rd[0][2:]
                rows = [[x[0], x[1]] + [_num(v) for v in x[2:]] for x in rd[1:] if x]
                nbytes += _append_rows(_dest(out, "sqlite", lane, table), "sqlite", table, fields, rows)
                rows_n += len(rows)
                nfiles += 1
            print("  %-12s %5d day file(s)%s, %d rows  %.0f s" % (table, len(_periods(lane, d0, d1)),
                  " (month)" if lane == "daily" else "", rows_n, time.time() - t0), flush=True)
    return nbytes, nfiles


def _markets_all(t, a, out, window, want_c, quiet=False, kinds=None):
    """Every symbol of every market kind over the window, 200 a call (the bars route's limit), paged by next_start,
    into the cadence files. A plan's daily row limit stops it cleanly; the same command later carries on (the batches
    already whole are kept in <out>\\.tilla_progress.json for this window). -> (bytes, files)"""
    start, end = window
    prog_p = os.path.join(out, ".tilla_progress.json")
    sig = "%s|%s|%s" % (a.format, start, end)
    try:
        prog = json.load(open(prog_p, encoding="utf-8"))
        same = prog.get("window") == sig
        done = set(prog.get("done", [])) if same else set()
        partial = dict(prog.get("partial") or {}) if same else {}  # a batch cut mid-paging carries on at its page
    except (OSError, ValueError):
        done, partial = set(), {}

    def save():
        json.dump({"window": sig, "done": sorted(done), "partial": partial}, open(prog_p, "w", encoding="utf-8"))
    nbytes, nfiles = 0, 0
    kinds = kinds or [k for k in KIND_LANES if not a.only or k in KIND_ONLY.get(a.only, set())]
    for kind in kinds:
        for lane in KIND_LANES[kind]:
            if want_c and lane not in want_c:
                continue
            # the lane's OWN markets (1min / hour = the 2,324 stocks & ETFs and 150 coins; daily = every market)
            syms = t._req("/v1/markets", {"symbols": kind, "lane": lane}).get("symbols") or []
            table, rows_n, t0 = "%s_%s" % (kind, lane), 0, time.time()
            for i in range(0, len(syms), 200):
                key = "%s|%s|%d" % (kind, lane, i)
                if key in done:
                    continue
                batch, s = ",".join(syms[i:i + 200]), partial.get(key, start)
                try:
                    while True:
                        try:
                            j = t.bars(batch, lane, kind, s, end, limit=50000)
                            data = j.get("data") or []
                            if data:
                                p = _dest(out, a.format, lane, table)
                                nbytes += _append_rows(p, a.format, table, j.get("fields") or [], data)
                                rows_n += len(data)
                            more, nxt = j.get("more"), j.get("next_start")
                        except TillaError as e:
                            if e.status == 429 and " day" not in str(e).lower():   # the minute budget: wait it out
                                time.sleep(61)
                                continue
                            raise
                        if not more or not nxt:
                            break
                        s = partial[key] = nxt                       # this page is in: a stop carries on after it
                        save()
                except TillaError as e:
                    if e.status == 429:
                        print("  STOPPED at %s %s: your plan's daily limit is reached (%s). Run the same command "
                              "again after 00:00 UTC - it carries on from here." % (kind, lane, e), flush=True)
                        save()
                        return nbytes, nfiles
                    if e.status in (400, 404):                 # one refused batch: say so, carry on with the next
                        print("  %s %s symbols %d-%d: %s" % (kind, lane, i + 1, i + 200, e), flush=True)
                        continue
                    raise
                done.add(key)
                partial.pop(key, None)
                save()
            if not quiet:
                print("  %-12s %5d symbols%s  %.0f s" % (table, len(syms), "" if a.format == "parquet" else
                                                   ", %d rows" % rows_n, time.time() - t0), flush=True)
    return nbytes, nfiles


def _append_rows(path, fmt, table, fields, rows):
    """Bars rows (timestamp, sym, fields...) added to a cadence file: SQLite table (one row per sym + bar) or a CSV
    that grows (the header once). -> the bytes this call added (not the whole file's size, so a download that
    appends 60 pages counts each byte once)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    before = os.path.getsize(path) if os.path.exists(path) else 0
    cols = ["timestamp", "sym"] + [f for f in fields if f not in ("timestamp", "sym")]
    if fmt == "sqlite":
        con = sqlite3.connect(path, timeout=60)     # follow's hourly market update and its tick share these files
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
    return os.path.getsize(path) - before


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
    """A CSV cell as SQLite should hold it: empty -> NULL, a number -> REAL (never a number stored as text)."""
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
        con = sqlite3.connect(path, timeout=60)     # follow's hourly market update and its tick share these files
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
# ---- CSV / PARQUET: ONE FILE PER TABLE PER PERIOD -------------------------------------------------------------------
# <out>\<cadence>\<table>\<period>.parquet | .csv.gz
#   table  = raw (every named series), node (our Bitcoin node), stocks, coins, futures, funding, premium
#   period = the UTC day on 1min / 5min / 10min / 30min / hour, the month on daily, the year on weekly / monthly /
#            quarterly. A bar is in the period its CLOSE falls in (the 00:00 bar closes the day before).
# Every file is written whole, beside, then moved in - never appended, never in pages. A period still open (today) is
# written again at each update until it is FINAL; a final period is never fetched again. <out>\.tilla_files.json
# records when each file was taken and how many rows it holds. DuckDB / pandas / Polars / Spark read a table as one
# dataset: read_parquet('data/parquet/1min/stocks/*.parquet').
_DATED = ("daily", "weekly", "monthly", "quarterly")
FILE_TABLES_ONLY = {"stocks": {"stocks"}, "crypto": {"coins", "futures", "funding", "premium"}, "node": {"node"},
                    "fx": {"raw"}, "macro": {"raw"}}


def _period_of(lane, d):
    """The period (the file's name) a UTC date belongs to on a lane."""
    return d.strftime("%Y-%m-%d") if lane not in _DATED else d.strftime("%Y-%m" if lane == "daily" else "%Y")


def _periods(lane, d0, d1):
    """Every period from the date d0 to d1 (both included), in order."""
    out, d = [], d0
    while d <= d1:
        p = _period_of(lane, d)
        if not out or out[-1] != p:
            out.append(p)
        d += timedelta(days=1)
    return out


def _span(p):
    """(first label, last label) of a period: a day = after its 00:00 up to the next day's 00:00; a month or a year
    by date (the daily and slower lanes are labelled by date)."""
    if len(p) == 10:
        d = datetime.strptime(p, "%Y-%m-%d")
        return d.strftime("%Y-%m-%d 00:00:01"), (d + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
    if len(p) == 7:
        return p + "-01", "%s-%02d" % (p, calendar.monthrange(int(p[:4]), int(p[5:7]))[1])
    return p + "-01-01", p + "-12-31"


def _final_at(lane, layer, p):
    """When a period is FINAL - no later value can reach it: a day 3 minutes after it closes (a venue a tick late),
    a node day two bars after (the API holds a node bar one bar), a daily or slower period two days after its last
    day (late printers, the stock day bars that land after the evening session)."""
    end = _t(_span(p)[1])
    if lane in _DATED:
        return end + 3 * 86400
    return end + 180 + (2 * STEP.get(lane, 60) if layer == "node" else 0)


def _fetch_period(t, fmt, table, lane, p, path):
    """One table, one period, ONE file - written beside and moved in. -> rows (0: nothing in that period, no file)"""
    if table in KIND_LANES:                                  # a market table: the API's whole-table file, every symbol
        route, q = "/v1/%s/table/%s" % (t.tier, lane), {"kind": table, "date": p}
        r = t._req(route, dict(q, format=fmt), raw=True,
                   headers={"Accept-Encoding": "identity"} if fmt == "parquet" else None)
        n = int(r.headers.get("X-Tilla-Rows") or 0)
        if not n:
            r.read()
            return 0
        if fmt == "parquet":
            _save(r, path)
            return n
        body = r.read()
    else:                                                    # the named series (raw) or our node: the lane's stream
        since, end = _span(p)
        route, q = "/v1/%s/resume/%s/%s" % (t.tier, table, lane), {"since": since, "end": end}
        r = t._req(route, dict(q, format="csv"), raw=True)
        body = r.read()
    if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
        body = gzip.decompress(body)
    n = len(body.splitlines()) - 1
    if n <= 0:
        return 0
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if fmt == "parquet":                                     # the named lane as Parquet, from the API itself
        _save(t._req(route, dict(q, format="parquet"), raw=True, headers={"Accept-Encoding": "identity"}), path)
        return n
    tmp = path + ".part"
    with gzip.open(tmp, "wb") as f:
        f.write(body)
    os.replace(tmp, path)
    return n


def _file_tables(t, a):
    """(table, layer, lane) of everything the plan holds - the named lanes, our node, every market table."""
    want = FILE_TABLES_ONLY.get(a.only) if getattr(a, "only", None) else None
    cads = {c.strip().replace("1hour", "hour") for c in (getattr(a, "cadence", None) or "").split(",") if c.strip()}
    out = []
    for layer, lanes in (t.inventory().get("lanes") or {}).items():
        for lane in lanes:
            if lane in STEP and (want is None or layer in want) and (not cads or lane in cads):
                out.append((layer, layer, lane))
    for kind, klanes in KIND_LANES.items():
        for lane in klanes:
            if (want is None or kind in want) and (not cads or lane in cads):
                out.append((kind, "raw", lane))
    return out


def _files_state(out):
    try:
        return json.load(open(os.path.join(out, ".tilla_files.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _files_save(out, st):
    tmp = os.path.join(out, ".tilla_files.json.tmp")
    json.dump(st, open(tmp, "w", encoding="utf-8"), indent=0, sort_keys=True)
    os.replace(tmp, os.path.join(out, ".tilla_files.json"))


def _sync_files(t, a, d0, d1, quiet=False, starts=None):
    """Every table, every period from d0 (or the table's own start, `starts`) to d1: each period not FINAL-and-held
    yet is fetched whole (today's is written again at each update); a final period is never fetched again.
    -> (files written, rows, seconds)"""
    out = os.path.abspath(a.out)
    st, ext, now, t0 = _files_state(out), (".parquet" if a.format == "parquet" else ".csv.gz"), time.time(), time.time()
    nf = nr = 0
    for table, layer, lane in _file_tables(t, a):
        tf = tn = 0
        t1 = time.time()
        for p in _periods(lane, (starts or {}).get((lane, table), d0), d1):
            if _t(_span(p)[0]) > now:
                continue                                     # a period that has not begun
            rel = "%s/%s/%s%s" % (lane, table, p, ext)
            path = os.path.join(out, lane, table, p + ext)
            got = st.get(rel)
            if got and got[0] >= _final_at(lane, layer, p) and (got[1] == 0 or os.path.exists(path)):
                continue                                     # final and held: never fetched again
            try:
                n = _fetch_period(t, a.format, table, lane, p, path)
            except TillaError as e:
                if e.status == 429:
                    print("  STOPPED at %s %s %s: your plan's daily limit is reached (%s). Run the same command again "
                          "after 00:00 UTC - it carries on from here." % (table, lane, p, e), flush=True)
                    _files_save(out, st)
                    return nf, nr, time.time() - t0
                if e.status in (400, 404):
                    print("  %s %s %s: %s" % (table, lane, p, e), flush=True)
                    continue
                raise
            st[rel] = [now, n]
            _files_save(out, st)                             # the file and its record move together
            if n:
                tf, tn = tf + 1, tn + n
        nf, nr = nf + tf, nr + tn
        if not quiet and tf:
            print("  %-8s %-9s %4d file(s) %11s rows  %4.0f s" % (table, lane, tf, format(tn, ","), time.time() - t1),
                  flush=True)
    return nf, nr, time.time() - t0


def _resume_starts(out):
    """Where a CSV / Parquet folder's resume begins, TABLE BY TABLE -> ({(lane, table): first UTC date}, the newest
    date any table holds), or (None, None) when nothing was downloaded. Each table starts at its own oldest period
    not final yet, or its newest period when all are final (so one open month file never makes every minute table
    start at the 1st of the month)."""
    per = {}
    for rel, (taken, _n) in _files_state(out).items():
        lane, table, name = rel.split("/")
        p = name.split(".")[0]
        d = datetime.strptime(p if len(p) == 10 else (p + "-01" if len(p) == 7 else p + "-01-01"), "%Y-%m-%d").date()
        o = per.setdefault((lane, table), ([], []))
        o[1].append(d)
        if taken < _final_at(lane, "node" if table == "node" else "raw", p):
            o[0].append(d)
    if not per:
        return None, None
    starts = {k: (min(op) if op else max(held)) for k, (op, held) in per.items()}
    return starts, max(max(held) for _op, held in per.values())


def _follow_files(t, a):
    """follow for CSV / Parquet: the resume (every table brought to now, period file by period file), then the box
    every minute as the bars land; at :02 each hour today's files are written again and any period that became final
    is written its last time."""
    out = os.path.abspath(a.out)
    starts, newest = _resume_starts(out)
    if not starts:
        sys.exit("Nothing downloaded in %s yet - run `python tilla.py download --format %s --days ... --out %s` first"
                 % (out, a.format, a.out))
    print("FOLLOW  plan %s, %s files -> %s" % (t.tier, a.format.upper(), out), flush=True)
    nf, nr, secs = _sync_files(t, a, newest, datetime.now(timezone.utc).date(), starts=starts)
    print(B_("RESUMED") + "  every table to now in %s%.1f s%s - %d file(s), %s rows" % (
        G, secs, X, nf, format(nr, ",")), flush=True)
    if getattr(a, "once", False):
        return
    print(D + "Ticking from the next minute. Today's files are written again each hour at :02. Ctrl-C to stop." + X,
          flush=True)
    prev, n, clean, busy = {}, 0, 0, [False]

    def hourly():
        try:
            st_, nw_ = _resume_starts(out)
            f, r, s = _sync_files(t, a, nw_ or newest, datetime.now(timezone.utc).date(), quiet=True, starts=st_)
            print(D + "  FILES  %d file(s) written again, %s rows, in %.0f s" % (f, format(r, ","), s) + X, flush=True)
        except (TillaError, OSError) as e:
            print("  FILES  update failed: %s - the next hour carries it" % e, flush=True)
        busy[0] = False
    try:
        while True:
            now = time.time()
            nxt = (int(now) // 60 + 1) * 60
            time.sleep(max(0.0, nxt - now + 1.0))
            drift_ms = int((time.time() - nxt - 1.0) * 1000)
            at = datetime.fromtimestamp(nxt, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            try:
                j = t.tick(at=at, wait=25)
            except (TillaError, OSError) as e:
                print("TICK %s  failed: %s - the next hourly file update carries it" % (at[11:16], e), flush=True)
                continue
            got = time.time()
            lanes = j.get("lanes") or {k: v for k, v in j.items() if isinstance(v, dict) and "/" in k}
            blocks, ok, raw_s, total_s = _tick_box(lanes, got, prev, j.get("card"))
            n += 1
            clean = clean + 1 if ok else 0
            if blocks:
                draw(n, nxt, blocks, drift_ms, raw_s, total_s, clean, False)
            if nxt % 3600 == 120 and not busy[0]:
                busy[0] = True
                threading.Thread(target=hourly, daemon=True).start()
    except KeyboardInterrupt:
        print("stopped - run `python tilla.py follow --format %s --out %s` again and it carries on" % (a.format, a.out))


def follow(t, a):
    """Resume to now, then tick with TILLA: every closed bar into the cadence files, a box every minute with the lag
    behind each bar's close."""
    _term()
    if a.format in ("csv", "parquet"):
        return _follow_files(t, a)
    os.makedirs(a.out, exist_ok=True)
    # THE SAME FILES AS THE DOWNLOAD: each lane's bars go to <out>\<cadence>.db, table <layer>_<lane>
    # (raw_1min in 1min.db ...), so follow carries on from the newest bar a download left; its own records (meta,
    # tick_lag, late_fill) live in <out>\follow.db. --layout one = everything in <out>\tilla.db.
    one = getattr(a, "layout", "split") == "one"
    db_path = os.path.join(a.out, "tilla.db" if one else "follow.db")
    db = sqlite3.connect(db_path, timeout=60)
    cons = {}

    def con(lk):
        if one:
            return db
        lane = lk.split("/")[-1]
        if lane not in cons:
            cons[lane] = sqlite3.connect(os.path.join(a.out, lane + ".db"), timeout=60)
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
        # Only the columns given change; the rest of the row stays (a tick or a correction that carries part of a
        # row never empties the other columns). A tick's empty value never erases a stored one;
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
                if last:     # the last 10 bars again - a bar a tick wrote with values still pending (then the
                    # follow stopped) gets them now; a stored value is never overwritten (put: COALESCE)
                    last = datetime.fromtimestamp(_t(last) - max(10 * STEP[lane], 3600), timezone.utc).strftime(
                        "%Y-%m-%d %H:%M:%S")
                since = last or start or (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
                n = pull(layer, lane, since)
                print("  RESUME %s/%s  %d bars since %s" % (layer, lane, n, since[:16]), flush=True)
                top = newest(lk)
                if top:                              # the newest bar may still hold pending values: ask it 3 more times
                    cols = [r[1] for r in con(lk).execute('PRAGMA table_info("%s")' % lk.replace("/", "_"))
                            if r[1] != "timestamp"]
                    recheck[(lk, top)] = [cols, -1, 0, False]
    recheck = {}                                     # (lane, bar) -> [series, empties allowed, tries, wait for a newer bar]
    def resume_markets(quiet=False, only=None):
        """Every stock / ETF, coin, future, funding and premium table this folder holds (only= those lanes), each
        from its own newest bar to the last closed minute (a bar already held is written again, never twice)."""
        tops = {}
        for kind, klanes in KIND_LANES.items():
            for lane in klanes:
                if only and lane not in only:
                    continue
                p = db_path if one else os.path.join(a.out, lane + ".db")
                if not os.path.exists(p):
                    continue
                c2 = sqlite3.connect(p, timeout=60)                  # its own connection: it also runs hourly, in a thread
                try:
                    v = c2.execute('SELECT max(timestamp) FROM "%s_%s"' % (kind, lane)).fetchone()[0]
                except sqlite3.OperationalError:
                    v = None
                c2.close()
                if v:
                    tops[(kind, lane)] = v
        if not tops:
            return 0.0
        t1 = time.time()
        now_m = datetime.now(timezone.utc).replace(second=0, microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
        if not quiet:
            commit()
        ns = argparse.Namespace(**dict(vars(a), format="sqlite"))
        for (kind, lane), top in sorted(tops.items()):               # each table from ITS OWN newest bar
            if not quiet:
                print("  RESUME %-13s since %s" % ("%s_%s" % (kind, lane), str(top)[:16]), flush=True)
            _markets_all(t, ns, a.out, (top, now_m), {lane}, True, kinds=[kind])
        return time.time() - t1
    t0 = time.time()
    resume()
    resume_markets()
    print(B_("RESUMED") + "  every lane and market to now in %s%.1f s%s%s" % (
        G, time.time() - t0, X, "" if getattr(a, "once", False) else " - a box every minute from the next one"),
        flush=True)
    if getattr(a, "once", False):
        commit()
        return
    busy = [False]

    def markets_update(lanes, say):
        try:
            s = resume_markets(quiet=True, only=lanes)
            if say:
                print(D + "  MARKETS  %s tables of every stock, coin and future to now in %.0f s" % (
                    " + ".join(sorted(lanes)), s) + X, flush=True)
        except (TillaError, OSError, sqlite3.Error) as e:
            print("  MARKETS  update failed: %s - the next update carries it" % e, flush=True)
        busy[0] = False

    def market_fixes():
        """Corrected stock / coin / futures values into the market tables this folder holds."""
        cur = db.execute("SELECT v FROM meta WHERE k='bars_until'").fetchone()
        cur, n = cur[0] if cur else since_fix, 0
        while True:
            try:
                c = t.changes_bars(cur)
            except (TillaError, OSError):
                return n                                             # asked again in 10 minutes, from the same place
            for kl, bars in (c.get("bars") or {}).items():           # {"stocks/1min": {bar: {symbol: {field: value}}}}
                kind, lane = kl.split("/")
                p, tb = db_path if one else os.path.join(a.out, lane + ".db"), "%s_%s" % (kind, lane)
                if not os.path.exists(p):
                    continue
                c2 = sqlite3.connect(p, timeout=60)
                have = {r[1] for r in c2.execute('PRAGMA table_info("%s")' % tb)}
                for lab, syms in bars.items():
                    for sym, vals in syms.items():
                        f = [x for x in vals if x in have]
                        if not f or not c2.execute('SELECT 1 FROM "%s" WHERE sym=? AND timestamp<=? LIMIT 1' % tb,
                                                   (sym, lab)).fetchone():
                            continue                                 # a bar from before this copy starts
                        n += len(f)
                        c2.execute('INSERT INTO "%s" (sym, timestamp, %s) VALUES (?, ?%s) ON CONFLICT(sym, timestamp) '
                                   'DO UPDATE SET %s' % (tb, ", ".join('"%s"' % x for x in f), ", ?" * len(f),
                                                         ", ".join('"%s"=excluded."%s"' % (x, x) for x in f)),
                                   [sym, lab] + [vals[x] for x in f])
                c2.commit()
                c2.close()
            cur = c.get("until") or cur
            db.execute("INSERT OR REPLACE INTO meta VALUES ('bars_until', ?)", (cur,))
            if not c.get("more"):
                return n
    prev_box, n_box, clean = {}, 0, 0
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
            drift_ms = int((time.time() - nxt - 1.0) * 1000)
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
            blocks, ok, raw_s, total_s = _tick_box(lanes, got, prev_box, j.get("card"))
            n_box += 1
            clean = clean + 1 if ok else 0
            if blocks:
                draw(n_box, nxt, blocks, drift_ms, raw_s, total_s, clean, False)
            extra = [p for p in parts if p.startswith("(")] + late       # refilled gaps, values that landed a tick late
            if extra:
                print(D + "  " + "  ".join(extra) + X, flush=True)
            # 4. EVERY MARKET TABLE, on its own cadence, beside the tick (a thread): the minute and 5-minute tables every
            # 5 minutes, the hour tables each hour at :02, the day tables at 03:02 UTC (the stock day bars land after
            # the evening session) - inside even a Free key's 10,000 requests a day
            due = set()
            if nxt % 300 == 60:
                due |= {"1min", "5min"}
            if nxt % 3600 == 120:
                due |= {"hour"}
            if nxt % 86400 == 3 * 3600 + 120:
                due |= {"daily"}
            if due and not busy[0]:
                busy[0] = True
                threading.Thread(target=markets_update, args=(due, "hour" in due), daemon=True).start()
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
                fixed += market_fixes()
                if fixed:
                    print("CHANGES  %d corrected value(s) applied" % fixed, flush=True)
                since_fix = c.get("until") or since_fix
                db.execute("INSERT OR REPLACE INTO meta VALUES ('changes_until', ?)", (since_fix,))
                commit()
                last_fix = got
    except KeyboardInterrupt:
        commit()
        print("stopped - run `python tilla.py follow` again and it carries on from the newest bar")


# =====================================================================================================================
# THE BOX - what follow (and dashboard) prints every tick: every lane your plan is owed at that boundary (Raw, Node) -
# filled / owed, new, same, closed, notes - and how many seconds after the bar's close it reached you.
# No key yet: `python tilla.py dashboard` shows the same box on the clock, marked DEMO.
# =====================================================================================================================
DASH_STEP = {"1min": 60, "5min": 300, "10min": 600, "15min": 900, "30min": 1800,
             "hour": 3600, "1hour": 3600, "4hour": 14400, "8hour": 28800}
G, Y, R, D, B, X = "\033[92m", "\033[93m", "\033[91m", "\033[2m", "\033[1m", "\033[0m"


def _term():
    os.system("")                                   # turns on colours in the Windows terminal
    try:
        sys.stdout.reconfigure(encoding="utf-8")    # the box lines print on every Windows console
    except Exception:                               # noqa: BLE001
        pass


def _tick_box(lanes, got, prev, card=None):
    """One tick's answer (/v1/<plan>/tick) -> the box's blocks, whether every owed lane is whole, the raw 1min lag and
    the slowest lag (seconds after each bar's close that it reached you).
    RAW = the WHOLE inventory owed at that cadence - every named series,
    every stock, coin and future - with got, pending, closed (a shut market: US stocks outside their session) and
    missing: the same numbers TILLA's base prints. Without a card (the base down) the named series alone are counted.
    A value pending on its first tick is normal (a venue that publishes a few seconds late): named, never a fault.
    Row: (lane, owed, got, pending, closed, notes, missing)."""
    blocks, lags, ok, card = {}, {}, True, card or {}
    for lk in sorted(lanes, key=lambda k: (k.split("/")[0] != "raw", DASH_STEP.get(k.split("/")[-1], 10 ** 9))):
        L = lanes[lk]
        ly, ln = lk.split("/")
        if ly not in ("raw", "node"):
            continue
        if L.get("bar") and ly == "raw":                 # node bars are released one bar late by design: no lag
            lags[lk] = got - _t(L["bar"])
        if ly == "node" and not L.get("error") and not L.get("complete"):
            # our node folds BLOCKS: a window in which no block landed has no bar - nothing is owed, not a fault
            blocks.setdefault(ly, []).append((ln, 0, 0, 0, 0, "no new block", 0))
            continue
        if L.get("error") or not L.get("complete"):
            ok = False
            blocks.setdefault(ly, []).append((ln, L.get("sold") or 0, 0, 0, 0, "not in yet", 0))
            continue
        vals, series, emp = L.get("values") or [], L.get("series") or [], L.get("empty") or {}
        prev[lk] = dict(zip(series, vals))
        cd = card.get(ln) if ly == "raw" else None
        if cd:
            owed, have, pend, shut, miss = cd["owed"], cd["got"], cd["pending"], cd["closed"], cd["missing"]
            notrade = cd.get("notrade") or 0
        else:
            sold = L.get("sold") or len(series)
            have = sum(1 for v in vals[:sold] if v is not None)
            pend, shut, miss, notrade = emp.get("pending") or 0, emp.get("closed") or 0, 0, 0
            owed = max(sold - (emp.get("none") or 0), 1)
        notes = []
        if notrade:
            notes.append("%s no trade" % format(notrade, ","))
        if pend:
            notes.append("%s pending" % format(pend, ","))
        if miss:
            ok = False
            notes.append("%s MISSING" % format(miss, ","))
        blocks.setdefault(ly, []).append((ln, owed, have, pend, shut + notrade, ", ".join(notes), miss))
    out = [({"raw": "Raw", "node": "Node"}[k], blocks[k]) for k in ("raw", "node") if k in blocks]
    slowest = max(lags.values()) if lags else 0.0
    return out, ok, lags.get("raw/1min", slowest), slowest


def colour(pct):
    return G if pct >= 99.95 else (Y if pct >= 95 else R)


def secs_colour(s):
    return G if s <= 7 else (Y if s <= 12 else R)


def _plain(s):
    for code in (G, Y, R, D, B, X):
        s = s.replace(code, "")
    return s


def row(cells, widths):
    """One table row; a cell may carry colour, padding is measured on the visible text."""
    out = []
    for c, w in zip(cells, widths):
        c = str(c)
        vis = _plain(c)
        if len(vis) > w - 2:
            c = vis = vis[:w - 2]
        out.append(" " + c + " " * (w - 1 - len(vis)))
    return "│" + "│".join(out) + "│"


def B_(s):
    return B + s + X


def draw(n, bar, blocks, drift_ms, raw_s, total_s, clean, demo):
    """blocks: [('Raw'|'Node', [(lane, owed, got, pending, closed, notes, missing)])] - the base card's columns."""
    W = [10, 9, 10, 10, 9, 10, 30]
    rule = lambda l, m, r: l + m.join("─" * w for w in W) + r
    out = ["", " " * 40 + B_("Tick %d" % n) + (Y + "   DEMO" + X if demo else ""),
           "  " + time.strftime("%H:%M", time.gmtime(bar)), rule("┌", "┬", "┐")]
    for bi, (name, lanes) in enumerate(blocks):
        owed = sum(x[1] for x in lanes)
        accounted = sum(x[2] + x[3] + x[4] for x in lanes)          # got + pending + closed: nothing unexplained
        missing = sum(x[6] for x in lanes)
        if owed:
            pct = 100.0 * min(accounted, owed) / owed
            c = R if missing else colour(pct)
            side = ["  " + c + "●" + X, " " + c + ("100%" if pct >= 99.95 and not missing else
                                                   ("%.2f%%" % min(pct, 99.99) if missing else "%.1f%%" % pct)) + X]
        else:                                               # nothing owed at this boundary (no new block): idle
            side = ["  " + D + "●" + X, " " + D + "idle" + X]
        out.append(row([name, "Lane", "Owed", "Got", "Pend", "Closed", "Notes"], W))
        lines = list(lanes) + [None] * max(0, 2 - len(lanes))
        for i, ln in enumerate(lines):
            first = side[i] if i < 2 else ""
            if ln is None:
                out.append(row([first, "", "", "", "", "", ""], W))
            else:
                lane, o, g, p, cl, notes, _m = ln
                f = (lambda v: format(v, ",")) if o else (lambda v: "-")
                out.append(row([first, lane, f(o), f(g), f(p), f(cl), notes], W))
        if len(lanes) > 1:
            tot = [sum(x[k] for x in lanes) for k in (1, 2, 3, 4)]
            out.append(row(["", "total"] + [format(v, ",") for v in tot] + [""], W))
        out.append(rule("├", "┼", "┤") if bi < len(blocks) - 1 else rule("└", "┴", "┘"))
    streak = (G + "%d TICKS CLEAN" % clean + X) if clean else (R + "STREAK BROKEN" + X)
    # THE LAG IS COUNTED FROM THE BAR'S CLOSE. TILLA's base starts its tick 4 s after the close (the sources have
    # published by then) and writes the bar about half a second later, so ~4.5 s here is the base's own speed.
    out.append("      %+dms drift  -  raw %s+%.1fs%s after the close  -  all %s+%.1fs%s  -  %s" % (
        drift_ms, secs_colour(raw_s), raw_s, X, secs_colour(total_s), total_s, X, streak))
    print(chr(10).join(out), flush=True)


def _t(label):
    """A bar label ('2026-10-28 12:05:00' or a bare date) as a unix time."""
    s = str(label)[:19]
    return calendar.timegm(time.strptime(s if len(s) > 10 else s + " 00:00:00", "%Y-%m-%d %H:%M:%S"))


def demo():
    """No key yet: the same box on the clock, marked DEMO, so you can see the layout (the numbers are a picture)."""
    _term()
    print(B_("TILLA") + "  DEMO - no key in .env yet. Get a free key at https://tillacrypto.com, paste it into .env,"
          " and run this again.")
    n, clean = 0, 0
    B = int(time.time()) // 60 * 60
    try:
        while True:
            B += 60
            while time.time() < B + 1:
                time.sleep(0.05)
            n += 1
            clean += 1
            pend = random.randint(20, 160)                  # the shape of a night minute: US stocks closed
            raw = [("1min", 18033, 18033 - 16268 - pend, pend, 16268, "%d pending" % pend, 0)]
            if B % 300 == 0:
                raw.append(("5min", 471, 471, 0, 0, "", 0))
            blocks = [("Raw", raw)]
            if B % 600 == 0:
                blocks.append(("Node", [("10min", 0, 0, 0, 0, "no new block", 0)]))
            draw(n, B, blocks, 0, 4.6, 4.6, clean, True)
    except KeyboardInterrupt:
        print("\nstopped.")


# ── TILLA SCAN FROM THE COMMAND LINE, IN CI, AND ON A WATCH (FLAGSHIP steps 5 + 6, 12-06) ─────────────────────────
# The scan runs on TILLA's hosted scanner (the MCP's tilla_scan - the same scanner as the website), called over plain
# HTTPS with the standard library. A text file (CSV, TSV, JSON, JSONL, and their .gz) is sent as text; Parquet, SQLite
# and Excel are scanned from a public link (https://...), or in the browser at https://tillacrypto.com. The file is
# read, checked and deleted at once; only the findings are kept, 1 hour. Free: 5 scans a day; a paid key: unlimited.
MCP_URL = os.environ.get("TILLA_MCP_URL", "https://mcp.tillacrypto.com/mcp")
TEXT_EXT = (".csv", ".tsv", ".txt", ".json", ".jsonl", ".ndjson")
EXIT_PASS, EXIT_FAIL, EXIT_ERROR = 0, 1, 2


class ScanError(Exception):
    pass


def _mcp(tool, args, key=None):
    """One MCP tools/call over HTTPS -> the tool's JSON answer (structuredContent, or its text). Raises ScanError."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": {k: v for k, v in args.items() if v is not None}}}).encode()
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": UA,
         "MCP-Protocol-Version": "2025-06-18"}
    if key:
        h["X-API-Key"] = key
    try:
        with urllib.request.urlopen(urllib.request.Request(MCP_URL, data=body, headers=h, method="POST"), timeout=900) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise ScanError("the scanner answered HTTP %s" % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise ScanError("could not reach the scanner at %s (%s)" % (MCP_URL, getattr(e, "reason", e)))
    msg = None
    for ln in raw.splitlines():                              # an event stream ("data: {...}") or one JSON body
        ln = ln[5:].strip() if ln.startswith("data:") else ln.strip()
        if ln.startswith("{"):
            try:
                msg = json.loads(ln)
            except ValueError:
                continue
    if not msg:
        raise ScanError("the scanner gave no answer")
    if msg.get("error"):
        raise ScanError(str(msg["error"].get("message") or msg["error"]))
    res = msg.get("result") or {}
    text = "".join(c.get("text", "") for c in res.get("content") or [] if isinstance(c, dict))
    out = res.get("structuredContent")
    if out is None:
        try:
            out = json.loads(text)
        except ValueError:
            out = {"error": "scan_failed", "message": text[:300]}
    if res.get("isError") or (isinstance(out, dict) and out.get("error") and not out.get("scan_id")):
        try:
            e = json.loads(text)
        except ValueError:
            e = out if isinstance(out, dict) else {}
        raise ScanError((e.get("message") or e.get("error") or text[:300]) if isinstance(e, dict) else text[:300])
    return out


def _scan_source(src):
    """A local text file -> {'data', 'filename'}; a link -> {'url', 'filename'}."""
    if src.startswith(("http://", "https://")):
        return {"url": src, "filename": os.path.basename(urllib.parse.urlsplit(src).path) or None}
    if not os.path.isfile(src):
        raise ScanError("no such file: %s" % src)
    name = os.path.basename(src)
    low = name.lower()
    gz = low.endswith(".gz")
    if not (low[:-3] if gz else low).endswith(TEXT_EXT):
        raise ScanError("%s is a binary format: scan it from a public link (tilla.py scan https://...), or drop it "
                        "on TILLA Scan at https://tillacrypto.com (it never leaves your browser there)" % name)
    raw = open(src, "rb").read()
    if gz:
        raw = gzip.decompress(raw)
        name = name[:-3]
    return {"data": raw.decode("utf-8", "replace"), "filename": name}


def _all_findings(scan_id, total):
    out, off = [], 0
    while off is not None and off < max(total, 1) and len(out) < 5000:
        r = _mcp("tilla_scan_findings", {"scan_id": scan_id, "offset": off, "limit": 200})
        out += r.get("findings") or []
        off = r.get("next_offset")
    return out


def _rules(a):
    mf = a.max_faults if a.max_faults is not None else (None if a.fail_on == "none" else 0)
    ml = a.max_looks if a.max_looks is not None else (0 if a.fail_on == "look" else None)
    return mf, ml, a.min_health


def _judge(r, mf, ml, mh):
    """The verdict on the client side too, so it holds whatever the server version: PASS / FAIL and each rule."""
    rules = []
    if mf is not None:
        rules.append({"rule": "faults <= %d" % mf, "pass": (r.get("faults") or 0) <= mf, "value": r.get("faults")})
    if ml is not None:
        rules.append({"rule": "to look at <= %d" % ml, "pass": (r.get("looks") or 0) <= ml, "value": r.get("looks")})
    if mh is not None:
        h = r.get("health_pct", r.get("health"))
        rules.append({"rule": "health >= %s%%" % mh, "pass": h is not None and h >= mh, "value": h})
    ok = all(x["pass"] for x in rules)
    return {"verdict": "PASS" if ok else "FAIL", "pass": ok, "rules": rules}


def scan(t, a):
    """tilla.py scan FILE|URL - one scan, a verdict, an exit code a pipeline acts on: 0 PASS, 1 FAIL, 2 error."""
    if not a.words:
        print("usage: python tilla.py scan <file or https link> [--fail-on fault|look|none] [--max-faults N] "
              "[--max-looks N] [--min-health 99.5] [--report scan.json]", file=sys.stderr)
        return EXIT_ERROR
    src = a.words[0]
    try:
        args = _scan_source(src)
        r = _mcp("tilla_scan", dict(args, api_key=t.key or None), t.key or None)
        sid = r.get("scan_id")
        fs = _all_findings(sid, (r.get("faults") or 0) + (r.get("looks") or 0)) if sid else (r.get("findings") or [])
    except ScanError as e:
        print("TILLA Scan: ERROR - %s" % e, file=sys.stderr)
        return EXIT_ERROR
    v = _judge(r, *_rules(a))
    h = r.get("health_pct", r.get("health"))
    print("TILLA Scan: %s - %s: %s rows, %s faults, %s to look at, health %s%% (rules: %s)" % (
        v["verdict"], os.path.basename(src), r.get("rows"), r.get("faults"), r.get("looks"),
        "?" if h is None else round(h, 3), ", ".join(x["rule"] for x in v["rules"]) or "none"))
    for f in fs[:a.show]:
        rows = f.get("rows") or f.get("first_rows") or []
        print("  %-5s %s | %s | %s%s" % (f.get("level"), f.get("table") or "", f.get("check") or f.get("problem"),
                                         f.get("column") or "", (" | rows " + ", ".join(map(str, rows[:8]))) if rows else ""))
    if len(fs) > a.show:
        print("  ... %d more (--show N, or --report file.json for all)" % (len(fs) - a.show))
    if a.report:
        json.dump({"file": src, "scan_id": sid, "verdict": v, "result": {k: r.get(k) for k in
                   ("rows", "cells", "faults", "looks", "health_pct", "health")}, "findings": fs},
                  open(a.report, "w", encoding="utf-8"), indent=2, default=str)
    return EXIT_PASS if v["pass"] else EXIT_FAIL


def _fkey(f):
    return "|".join(str(f.get(k) or "") for k in ("level", "table", "column")) + "|" + str(f.get("check") or f.get("problem") or "")


def _every(s):
    s = (s or "1h").strip().lower()
    n, u = (int(s[:-1]), s[-1]) if s[-1] in "smhd" else (int(s), "s")
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[u]


def watch(t, a):
    """tilla.py watch FILE|URL --every 1h - scans each new version and prints only what CHANGED since the last scan:
    new findings (with their rows), findings gone, the verdict if it flipped. --once: one comparison, then exit
    (0 = nothing new, 1 = new faults or the verdict fell to FAIL, 2 = error) - for cron or a CI schedule. The last
    scan is kept in --state (default <file>.tillawatch.json), never the data itself."""
    if not a.words:
        print("usage: python tilla.py watch <file or https link> [--every 1h] [--once] [--state file]", file=sys.stderr)
        return EXIT_ERROR
    src = a.words[0]
    state = a.state or (os.path.basename(urllib.parse.urlsplit(src).path or "scan") + ".tillawatch.json")
    mf, ml, mh = _rules(a)
    while True:
        try:
            prev = json.load(open(state, encoding="utf-8"))
        except (OSError, ValueError):
            prev = None
        sig = None
        if not src.startswith(("http://", "https://")) and os.path.isfile(src):
            import hashlib
            sig = hashlib.sha256(open(src, "rb").read()).hexdigest()
        code = EXIT_PASS
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        if prev and sig and prev.get("sha256") == sig:
            print("%s  unchanged since %s (same file) - not scanned" % (stamp, prev.get("at")))
        else:
            try:
                r = _mcp("tilla_scan", dict(_scan_source(src), api_key=t.key or None), t.key or None)
                fs = _all_findings(r.get("scan_id"), (r.get("faults") or 0) + (r.get("looks") or 0))
            except ScanError as e:
                print("%s  ERROR - %s" % (stamp, e), file=sys.stderr)
                code = EXIT_ERROR
            else:
                v = _judge(r, mf, ml, mh)
                now = {_fkey(f): f for f in fs}
                old = {k: None for k in (prev or {}).get("findings", [])}
                new = [now[k] for k in now if k not in old]
                gone = [k for k in old if k not in now]
                pv = (prev or {}).get("verdict")
                if prev is None:
                    print("%s  first scan: %s - %s faults, %s to look at" % (stamp, v["verdict"], r.get("faults"), r.get("looks")))
                elif not new and not gone and pv == v["verdict"]:
                    print("%s  no change (%s, %s faults)" % (stamp, v["verdict"], r.get("faults")))
                else:
                    print("%s  CHANGED: %s -> %s, %d new finding(s), %d gone" % (stamp, pv, v["verdict"], len(new), len(gone)))
                    for f in new[:a.show]:
                        rows = f.get("rows") or f.get("first_rows") or []
                        print("  NEW   %-5s %s | %s | %s%s" % (f.get("level"), f.get("table") or "", f.get("check") or f.get("problem"),
                                                         f.get("column") or "", (" | rows " + ", ".join(map(str, rows[:8]))) if rows else ""))
                    for k in gone[:a.show]:
                        print("  GONE  %s" % k.replace("|", " | "))
                if prev is not None and (any(f.get("level") == "FAULT" for f in new) or (pv == "PASS" and not v["pass"])):
                    code = EXIT_FAIL
                json.dump({"src": src, "sha256": sig, "at": stamp, "verdict": v["verdict"], "faults": r.get("faults"),
                           "looks": r.get("looks"), "findings": sorted(now)}, open(state, "w", encoding="utf-8"), indent=1)
        if a.once:
            return code
        time.sleep(_every(a.every))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("plan", "download", "follow", "dashboard", "search", "coverage", "scan", "watch"))
    ap.add_argument("--fail-on", choices=("fault", "look", "none"), default="fault",
                    help="scan / watch: FAIL (exit 1) on any fault (default), on any fault or look, or never")
    ap.add_argument("--max-faults", type=int, help="scan / watch: FAIL above this many faults")
    ap.add_argument("--max-looks", type=int, help="scan / watch: FAIL above this many looks")
    ap.add_argument("--min-health", type=float, help="scan / watch: FAIL below this health %% (e.g. 99.5)")
    ap.add_argument("--report", help="scan: write the verdict and every finding to this JSON file")
    ap.add_argument("--show", type=int, default=20, help="scan / watch: findings printed (default 20)")
    ap.add_argument("--every", default="1h", help="watch: how often (30m, 1h, 1d)")
    ap.add_argument("--state", help="watch: where the last scan is kept (default <file>.tillawatch.json)")
    ap.add_argument("--keep", help="dashboard: keep every bar in this one SQLite file (= follow --layout one)")
    ap.add_argument("--once", action="store_true", help="follow: resume to now, then stop (no ticking)")
    ap.add_argument("words", nargs="*")
    ap.add_argument("--key")
    ap.add_argument("--out", default="tilla_data")
    ap.add_argument("--format", choices=sorted(FMT), default=None,
                    help="download: parquet (default) | csv | sqlite; follow: sqlite (default) | csv | parquet")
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
    if a.format is None:
        a.format = "sqlite" if a.cmd == "follow" else "parquet"
    if (a.start or a.end) and not a.days:                    # --start / --end = --days start..end (end: today)
        a.days = "%s..%s" % (a.start or a.end, a.end or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    _LAYOUT[0] = a.layout
    t = Tilla(a.key)
    if a.cmd == "scan":
        sys.exit(scan(t, a))
    if a.cmd == "watch":
        try:
            sys.exit(watch(t, a))
        except KeyboardInterrupt:
            sys.exit(EXIT_PASS)
    if a.cmd == "dashboard":                                 # the same box as follow, into the same files
        if not t.key:
            return demo()
        a.cmd, a.format = "follow", "sqlite"
        if a.keep:                                           # --keep tilla.db: everything in that one file
            a.out, a.layout = os.path.dirname(os.path.abspath(a.keep)), "one"
            _LAYOUT[0] = "one"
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
