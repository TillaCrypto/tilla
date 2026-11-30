"""TILLA terminal dashboard - one box per tick, the moment the bar arrives.

    1. put your key in .env next to this file:   TILLA_API_KEY=tk_live_...
    2. python tilla_dashboard.py                  watch every tick
       python tilla_dashboard.py --keep tilla.db  and keep every bar: resume, tick, heal - all three, in one command
                                                    resume  fills the file from where it stopped
                                                    tick    adds every new bar the moment it lands
                                                    heal    every 10 minutes, applies every value we corrected

Every box also shows your watchlist of markets - coins and US stocks / ETFs, one bar each per minute, and how many
seconds after the close it reached you. Set it in .env (up to 200 of each; any of the 524 coins or 12,927 stocks):
    TILLA_COINS=btc,eth,sol
    TILLA_STOCKS=SPY,QQQ,AAPL,NVDA

No key yet? It still runs: the same box on the clock, marked DEMO, so you can see the layout.
Standard library only (Python 3.8+). Get a free key at https://tillacrypto.com
"""
import calendar
import csv
import io
import json
import os
import random
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request

API = "https://api.tillacrypto.com"
HERE = os.path.dirname(os.path.abspath(__file__))
STEP = {"1min": 60, "5min": 300, "10min": 600, "15min": 900, "30min": 1800,
        "hour": 3600, "1hour": 3600, "4hour": 14400, "8hour": 28800}

os.system("")                                   # turns on colours in the Windows terminal
try:
    sys.stdout.reconfigure(encoding="utf-8")    # the box lines print on every Windows console
except Exception:                               # noqa: BLE001
    pass
G, Y, R, D, B, X = "\033[92m", "\033[93m", "\033[91m", "\033[2m", "\033[1m", "\033[0m"


def load_env():
    env = {}
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k.startswith("TILLA_")})
    return env


def get(path, key, params=None, timeout=60):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"X-API-Key": key, "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


UA = "tilla-dashboard/2.0"
DEF_COINS, DEF_STOCKS = "btc,eth,sol,xrp,doge", "SPY,QQQ,AAPL,NVDA,MSFT,TSLA"


def watchlist(env):
    """[(kind, [symbols])] from .env - coins by ticker (btc) or pair (BTCUSDT), stocks / ETFs by ticker."""
    out = []
    for kind, name, dflt in (("coins", "TILLA_COINS", DEF_COINS), ("stocks", "TILLA_STOCKS", DEF_STOCKS)):
        syms = [s.strip().upper() for s in env.get(name, dflt).split(",") if s.strip()][:200]
        if syms:
            out.append((kind, syms))
    return out


def bars_at(key, tier, kind, syms, at):
    """One market bar per symbol at the bar labelled `at` -> {symbol: {field: value}} (empty until it lands)."""
    d = get("/v1/%s/bars/1min" % tier, key, {"markets": ",".join(syms), "kind": kind, "start": at, "end": at},
            timeout=30)
    f = d.get("fields") or []
    return {r[1]: dict(zip(f, r[2:])) for r in d.get("data") or [] if r[0] == at}, d.get("markets") or []


def us_session(t):
    """True inside the US regular session (9:30-16:00 New York, Monday-Friday) at unix time t. New York's offset by
    the US rule (daylight time from the second Sunday of March to the first Sunday of November, at 2:00 local).
    Holidays are not listed here: on one, the venue's own newest bar is hours old and the row reads closed anyway."""
    y = time.gmtime(t).tm_year

    def sunday(month, nth):                      # the nth Sunday of a month, as a day of the month
        first = calendar.weekday(y, month, 1)    # Monday = 0
        return 1 + (6 - first) % 7 + 7 * (nth - 1)
    dst_on = calendar.timegm((y, 3, sunday(3, 2), 7, 0, 0))     # 2:00 EST = 7:00 UTC
    dst_off = calendar.timegm((y, 11, sunday(11, 1), 6, 0, 0))  # 2:00 EDT = 6:00 UTC
    ny = time.gmtime(t - (4 if dst_on <= t < dst_off else 5) * 3600)
    mins = ny.tm_hour * 60 + ny.tm_min
    return ny.tm_wday < 5 and 9 * 60 + 30 < mins <= 16 * 60     # a 1min bar labelled by its close: 9:31 .. 16:00


def newest_bar(key, tier, kind, syms):
    """The newest bar the venue has for these markets (a shut stock market answers with its last close)."""
    d = get("/v1/%s/bars/1min" % tier, key, {"markets": ",".join(syms), "kind": kind, "limit": 1}, timeout=30)
    rows = d.get("data") or []
    return rows[-1][0] if rows else None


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


def draw(n, bar, blocks, drift_ms, raw_s, total_s, clean, demo):
    """blocks: [('Raw'|'Derived'|'Node', [(lane, filled, owed, new, same, carried, notes)])]"""
    W = [10, 13, 15, 9, 9, 10, 18]
    rule = lambda l, m, r: l + m.join("─" * w for w in W) + r
    out = ["", " " * 40 + B_("Tick %d" % n) + (Y + "   DEMO" + X if demo else ""),
           "  " + time.strftime("%H:%M", time.gmtime(bar)), rule("┌", "┬", "┐")]
    for bi, (name, lanes) in enumerate(blocks):
        filled = sum(x[1] for x in lanes)
        owed = sum(x[2] for x in lanes) or 1
        pct = 100.0 * filled / owed
        c = colour(pct)
        side = ["  " + c + "●" + X, " " + c + ("100%" if pct >= 99.95 else "%.1f%%" % pct) + X]
        out.append(row([name, "Lane", "Filled / owed", "New", "Same", "Closed", "Notes"], W))
        lines = list(lanes) + [None] * max(0, 2 - len(lanes))
        for i, ln in enumerate(lines):
            first = side[i] if i < 2 else ""
            if ln is None:
                out.append(row([first, "", "", "", "", "", ""], W))
            else:
                lane, f, o, new, same, car, notes = ln
                out.append(row([first, lane, "%s/%s" % (format(f, ","), format(o, ",")), format(new, ","),
                                format(same, ","), format(car, ","), notes], W))
        out.append(rule("├", "┼", "┤") if bi < len(blocks) - 1 else rule("└", "┴", "┘"))
    streak = (G + "%d TICKS CLEAN" % clean + X) if clean else (R + "STREAK BROKEN" + X)
    out.append("          %+dms drift  -  raw %s%.1fs%s  -  %s%.1fs%s total  -  %s" % (
        drift_ms, secs_colour(raw_s), raw_s, X, secs_colour(total_s), total_s, X, streak))
    print(chr(10).join(out), flush=True)


def B_(s):
    return B + s + X


# ---- live: the API's tick call, held until each bar is written ---------------------------------------
def group_of(layer, lane):
    """Lanes asked together by when they are written, so a fast lane never waits for a slow one."""
    if layer == "node":
        return "node"
    if layer == "raw":
        return "raw1" if lane == "1min" else ("raw5" if lane in ("5min", "30min") else "slow")
    return "drv1" if lane in ("1min", "5min", "10min", "15min", "30min") else "slow"


# Your file: every series is named once (`series`), every value is one small row (`vals`: series id, the bar as a
# unix time, the value), and the view `bars` reads like a plain table - layer, lane, bar, series, value:
#     SELECT * FROM bars WHERE lane = '1min'
# This keeps the file close to the size of the data.
def open_keep(path):
    db = sqlite3.connect(path, check_same_thread=False)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='bars' AND type='table'").fetchone():
        sys.exit("%s was written by an older version of this dashboard - start a new file with --keep" % path)
    db.execute("CREATE TABLE IF NOT EXISTS series (id INTEGER PRIMARY KEY, layer TEXT, lane TEXT, name TEXT, "
               "UNIQUE (layer, lane, name))")
    db.execute("CREATE TABLE IF NOT EXISTS vals (sid INTEGER, t INTEGER, value REAL, PRIMARY KEY (sid, t)) WITHOUT ROWID")
    db.execute("CREATE VIEW IF NOT EXISTS bars AS SELECT s.layer, s.lane, datetime(v.t, 'unixepoch') AS bar, "
               "s.name AS series, v.value FROM vals v JOIN series s ON s.id = v.sid")
    db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    return db


def _t(label):
    """A bar label ('2026-10-28 12:05:00' or a bare date) as a unix time."""
    s = str(label)[:19]
    return calendar.timegm(time.strptime(s if len(s) > 10 else s + " 00:00:00", "%Y-%m-%d %H:%M:%S"))


def _edge(db, ly, ln, fn):
    """The first (fn='min') or last ('max') bar this file holds on a lane, as a label, or None."""
    r = db.execute("SELECT %s(t) FROM vals WHERE sid IN (SELECT id FROM series WHERE layer=? AND lane=?)" % fn,
                   (ly, ln)).fetchone()[0]
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(r)) if r is not None else None


_SID = {}


DB_LOCK = threading.Lock()


def heal(db, key, tier, quiet=False):
    """Every value we corrected since the last heal (GET /changes), written over the bars this file holds.
    Where it stopped is kept in the file, so a restart heals what it missed."""
    with DB_LOCK:
        r = db.execute("SELECT v FROM meta WHERE k='heal_until'").fetchone()
    since = r[0] if r and r[0] else time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 7200))
    total = 0
    while True:
        while quiet and time.time() % 60 < 25:          # never in the seconds a new bar is being served
            time.sleep(0.5)
        d = get("/v1/%s/changes" % tier, key, {"since": since}, timeout=120)
        with DB_LOCK:
            for name, bars in (d.get("lanes") or {}).items():
                ly, ln = name.split("/")
                first = _edge(db, ly, ln, "min")
                for bar, cells in bars.items():
                    if first and _t(bar) >= _t(first):   # only bars this file holds - never a half-filled old bar
                        keep_rows(db, ly, ln, bar, list(cells), list(cells.values()))
                        total += len(cells)
            since = d.get("until") or since
            db.execute("INSERT OR REPLACE INTO meta VALUES ('heal_until', ?)", (since,))
            db.commit()
        if not d.get("more"):
            break
    print("  %sHEAL%s %s  %s value(s) we corrected, applied to your file" % (
        G, X, time.strftime("%H:%M:%S", time.gmtime()), format(total, ",")), flush=True)


def heal_loop(db, key, tier):
    while True:
        time.sleep(600)
        try:
            heal(db, key, tier, quiet=True)
        except Exception as e:                                              # noqa: BLE001
            print("  heal: %s - tries again in 10 minutes" % e, flush=True)


def keep_rows(db, layer, lane, bar, series, values):
    ids = []
    for s in series:
        k = (layer, lane, s)
        if k not in _SID:
            db.execute("INSERT OR IGNORE INTO series (layer, lane, name) VALUES (?,?,?)", k)
            _SID[k] = db.execute("SELECT id FROM series WHERE layer=? AND lane=? AND name=?", k).fetchone()[0]
        ids.append(_SID[k])
    t = _t(bar)
    db.executemany("INSERT OR REPLACE INTO vals VALUES (?,?,?)",
                   [(i, t, v) for i, v in zip(ids, values) if v is not None])


def resume(db, key, tier, lanes):
    """Everything since the file's last bar on each lane (a new file starts one hour back). As CSV: the series
    names come once, in the header, not once per bar."""
    first = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 3600))
    total = 0
    for ly, ln in lanes:
        since = _edge(db, ly, ln, "max") or first
        url = API + "/v1/%s/resume/%s/%s?" % (tier, ly, ln) + urllib.parse.urlencode({"since": since, "format": "csv"})
        req = urllib.request.Request(url, headers={"X-API-Key": key, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                head = None
                for line in csv.reader(io.TextIOWrapper(r, encoding="utf-8")):
                    if head is None:
                        head = line[1:]
                        continue
                    if line and line[0]:
                        keep_rows(db, ly, ln, line[0], head, [float(x) if x else None for x in line[1:]])
                        total += 1
        except Exception as e:                                              # noqa: BLE001
            print("  resume %s/%s: %s" % (ly, ln, e))
        db.commit()
    print("  resumed %s bar(s) into the file - now healing, then ticking" % format(total, ","))


def resume_markets(db, key, tier, wl):
    """Your watchlist since the file's last market bar (a new file starts one hour back), page by page.
    In the file a market is layer 'coins' or 'stocks', lane '1min', series SYMBOL_field (BTCUSDT_close)."""
    first = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 3600))
    for kind, syms in wl:
        start, total = _edge(db, kind, "1min", "max") or first, 0
        try:
            while True:
                d = get("/v1/%s/bars/1min" % tier, key, {"markets": ",".join(syms), "kind": kind, "start": start,
                                                         "limit": 10000}, timeout=120)
                f = d.get("fields") or []
                for r in d.get("data") or []:
                    keep_rows(db, kind, "1min", r[0], ["%s_%s" % (r[1], x) for x in f], r[2:])
                    total += 1
                db.commit()
                if not (d.get("more") and d.get("next_start")) or d["next_start"] <= start:
                    break
                start = d["next_start"]
        except Exception as e:                                              # noqa: BLE001
            print("  resume %s: %s" % (kind, e))
        print("  resumed %s %s bar(s) into the file" % (format(total, ","), kind))


# WHEN THE WATCHLIST IS ASKED: a market bar lands a few seconds after the minute (the base stores it the moment the
# venue answers). Four asks at most per kind per minute, stopping the moment every market is in - so a Free key's
# 10,000 requests a day cover the dashboard all day with room to spare.
MK_ASKS = (8, 18, 33, 50)


def markets_tick(key, tier, kind, syms, at, B, prev):
    """The watchlist's bar at `at` -> one row for the box, plus what it got (for --keep)."""
    got, names, by = {}, [], None
    for s in MK_ASKS:
        while time.time() < B + s:
            time.sleep(0.05)
        try:
            g, names = bars_at(key, tier, kind, syms, at)
        except Exception as e:                                              # noqa: BLE001
            return (kind + " 1min", 0, len(syms), 0, 0, 0, str(e)[:20]), {}, False, time.time() - B
        if len(g) > len(got):
            by = time.time() - B
        got = g
        if names and len(got) >= len(names):
            break
        if kind == "stocks" and not us_session(B):
            break                                       # the market is shut: what traded after hours is all there is
    owed = len(names) or len(syms)
    shut = 0
    if len(got) < owed and kind == "stocks":
        if not us_session(B):                                   # after hours: a stock with no bar did not trade
            shut = owed - len(got)
        else:
            try:                                                # a holiday: the venue's own newest bar is old
                nb = newest_bar(key, tier, kind, syms)
                if nb is None or time.time() - _t(nb) > 900:
                    shut = owed - len(got)
            except Exception:                                               # noqa: BLE001
                pass
    new = sum(1 for sym, v in got.items() if prev.get(sym) != v.get("close"))
    for sym, v in got.items():
        prev[sym] = v.get("close")
    miss = owed - len(got) - shut
    notes = ("market closed" if shut else "") + ("%d no bar yet" % miss if miss else "") + \
            (("by %ds" % by) if by and not shut and not miss else "")
    return (kind + " 1min", len(got) + shut, owed, new, len(got) - new, shut, notes), got, miss == 0, by or 0.0


def live(key, tier, keep=None, wl=()):
    inv = get("/v1/inventory", key)
    tier = tier or inv.get("tier") or "free"
    lanes = [(ly, ln) for ly in ("raw", "derived", "node")
             for ln in sorted(((inv.get("lanes") or {}).get(ly) or {}), key=lambda x: STEP.get(x, 10 ** 9))
             if ln in STEP]
    print(B_("TILLA") + "  %s tier  -  %d lanes  -  watchlist %s  -  a box every minute, the moment the bar lands. "
          "Ctrl-C to stop." % (tier.upper(), len(lanes), " + ".join("%d %s" % (len(s), k) for k, s in wl) or "off"))
    db = open_keep(keep) if keep else None
    mk_prev = {k: {} for k, _s in wl}
    if db:
        resume(db, key, tier, lanes)
        resume_markets(db, key, tier, wl)
        try:
            heal(db, key, tier)
        except Exception as e:                                              # noqa: BLE001
            print("  heal: %s" % e)
        threading.Thread(target=heal_loop, args=(db, key, tier), daemon=True).start()
    prev, n, clean = {}, 0, 0
    B = int(time.time()) // 60 * 60
    while True:
        B += 60
        while time.time() < B + 1:
            time.sleep(0.05)
        n += 1
        drift_ms = int((time.time() - B - 1) * 1000)
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(B))
        groups = {}
        for ly, ln in lanes:
            if B % STEP[ln] == 0:
                groups.setdefault(group_of(ly, ln), []).append("%s/%s" % (ly, ln))
        got, lock = {}, threading.Lock()

        def ask(names):
            # the API holds this at most 45 s, so no answer by 55 s means the request was lost on the way:
            # send it again rather than lose the minute
            for attempt in range(3):
                try:
                    d = get("/v1/%s/tick" % tier, key, {"at": at, "lanes": ",".join(names), "wait": 45}, timeout=55)
                    break
                except Exception as e:                                      # noqa: BLE001
                    d = {"lanes": {nm: {"error": str(e)} for nm in names}}
                    if time.time() > B + 110:
                        break
                    time.sleep(1)
            with lock:
                for nm, L in (d.get("lanes") or {}).items():
                    got[nm] = (L, time.time() - B)
        mk = {}

        def ask_mk(kind, syms):
            r = markets_tick(key, tier, kind, syms, at, B, mk_prev[kind])
            with lock:
                mk[kind] = r                            # (row, bars, whole, seconds after the close it landed)
        ths = [threading.Thread(target=ask, args=(v,)) for v in groups.values()]
        ths += [threading.Thread(target=ask_mk, args=(k, s)) for k, s in wl]
        [t.start() for t in ths]
        [t.join() for t in ths]
        blocks, raw_s, ok = {}, 0.0, True
        for nm in sorted(got, key=lambda k: (k.split("/")[0], STEP.get(k.split("/")[1], 0))):
            L, s = got[nm]
            ly, ln = nm.split("/")
            if ly == "node" and not L.get("error") and not L.get("complete"):
                # our node folds BLOCKS: a ten-minute window in which no block landed has no bar - not a fault
                blocks.setdefault(ly, []).append((ln, 0, 0, 0, 0, 0, "no block in window"))
                continue
            if L.get("error") or not L.get("complete"):
                ok = False
                blocks.setdefault(ly, []).append((ln, 0, L.get("sold") or 0, 0, 0, 0, "not in yet"))
                continue
            vals = L.get("values") or []
            series = L.get("series") or []
            emp = L.get("empty") or {}
            sold = L.get("sold") or len(series)
            # the first `sold` series are the tier's; any after them are kept in the file but not counted
            have = sum(1 for v in vals[:sold] if v is not None)
            owed = max(sold - (emp.get("none") or 0), 1)
            before = prev.get(nm) or {}
            new = sum(1 for k, v in zip(series[:sold], vals[:sold]) if v is not None and before.get(k) != v)
            same = have - new
            prev[nm] = dict(zip(series, vals))
            if db:
                with DB_LOCK:
                    keep_rows(db, ly, ln, L.get("bar"), series, vals)
            notes = ("%d pending" % emp["pending"]) if emp.get("pending") else ""
            # A VALUE PENDING ON ITS FIRST TICK IS NORMAL - a venue that publishes a few seconds late (thin FX pairs,
            # late printers); it lands on the next ask of this bar. It is named in Notes and does not turn the dot,
            # the same rule the base's own card follows.
            blocks.setdefault(ly, []).append((ln, min(have + (emp.get("closed") or 0) + (emp.get("pending") or 0),
                                                      owed), owed, new, same, emp.get("closed") or 0, notes))
            if ly == "raw" and ln == "1min":
                raw_s = s
        for kind, _syms in wl:
            line, bars, whole, _s = mk.get(kind) or ((kind + " 1min", 0, 0, 0, 0, 0, "no answer"), {}, False, 0)
            blocks.setdefault("markets", []).append(line)
            ok = ok and whole
            if db and bars:
                with DB_LOCK:
                    for sym, v in bars.items():
                        keep_rows(db, kind, "1min", at, ["%s_%s" % (sym, f) for f in v], list(v.values()))
        if db:
            with DB_LOCK:
                db.commit()
        total_s = max([s for _L, s in got.values()] + [v[3] for v in mk.values()] or [0])
        clean = clean + 1 if ok else 0
        names = {"raw": "Raw", "derived": "Derived", "node": "Node", "markets": "Markets"}
        draw(n, B, [(names[k], blocks[k]) for k in ("raw", "derived", "node", "markets") if k in blocks], drift_ms,
             raw_s or total_s, total_s, clean, False)


# ---- demo: no key yet - the same box on the clock ----------------------------------------------------
def demo():
    print(B_("TILLA") + "  DEMO - no key in .env yet. Get a free key at https://tillacrypto.com, paste it into .env,"
          " and run this again.")
    n, clean = 0, 0
    B = int(time.time()) // 60 * 60
    while True:
        B += 60
        while time.time() < B + 1:
            time.sleep(0.05)
        n += 1
        clean += 1
        raw = [("1min", 1765, 1765, random.randint(1500, 1700), 0, 0, "")]
        node = [("1min", 61, 61, random.randint(5, 20), 0, 0, "")]
        mkt = [("coins 1min", 5, 5, 5, 0, 0, "by 9s"), ("stocks 1min", 6, 6, 6, 0, 0, "by 9s")]
        if B % 300 == 0:
            raw.append(("5min", 471, 471, 469, 0, 0, ""))
        for lst in (raw, node):
            lst[:] = [(a, b, c, d, b - d - f, f, g) for a, b, c, d, _e, f, g in lst]
        draw(n, B, [("Raw", raw), ("Node", node), ("Markets", mkt)], 0, 5.0, 9.0, clean, True)


if __name__ == "__main__":
    env = load_env()
    key = env.get("TILLA_API_KEY", "")
    try:
        keep = sys.argv[sys.argv.index("--keep") + 1] if "--keep" in sys.argv[:-1] else None
        if key:
            live(key, env.get("TILLA_TIER", "").lower(), keep, watchlist(env))
        else:
            demo()
    except KeyboardInterrupt:
        print("\nstopped.")
    except Exception as e:                                                  # noqa: BLE001
        print("\n%s%s%s" % (R, e, X))
        print("Check the key in .env and your internet connection. Docs: https://tillacrypto.com (Docs tab)")
        sys.exit(1)
