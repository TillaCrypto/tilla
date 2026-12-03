"""Check our numbers: TILLA's values side by side with each source's own public data.

    python examples/check_our_numbers.py

1. Bitcoin: the last 60 one-minute closes against Binance's own BTCUSDT candles.
2. The 10-year Treasury yield: the last 20 days against FRED's own public file (DGS10).
3. Bitcoin block height: TILLA's node against mempool.space.
Standard library only. A free key works (see _tilla.py).
"""
import csv
import datetime as dt
import io
import json
import urllib.request

from _tilla import get, tier

UA = {"User-Agent": "tilla-check-our-numbers/1.0"}


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read().decode("utf-8")


t = tier()

# 1. Bitcoin, 1 minute. A TILLA bar is labelled by its close; a Binance candle by its open, one minute earlier.
ours = {r[0]: float(r[5]) for r in get(f"/v1/{t}/bars/1min", markets="btc", kind="coins", limit=60)["data"] if r[5] is not None}
theirs = {}
for k in json.loads(fetch("https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1m&limit=120")):
    close_at = dt.datetime.fromtimestamp(k[0] / 1000 + 60, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    theirs[close_at] = float(k[4])
both = sorted(set(ours) & set(theirs))
same = sum(ours[b] == theirs[b] for b in both)
print(f"1. BTC 1-minute close vs Binance: {same} of {len(both)} bars equal")
for b in [b for b in both if ours[b] != theirs[b]][:5]:
    print(f"   {b}  TILLA {ours[b]}  Binance {theirs[b]}")

# 2. The 10-year Treasury yield, daily, against FRED's own public file (series DGS10, the source TILLA reads).
d = get(f"/v1/{t}/raw/daily", series="ust_10y", limit=20)
col = 1 + d["series"].index("ust_10y")
ours = {r[0][:10]: float(r[col]) for r in d["data"] if r[col] is not None}
theirs = {}
for r in csv.DictReader(io.StringIO(fetch("https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10"))):
    v = list(r.values())
    if v[1] not in ("", "."):
        theirs[v[0]] = float(v[1])
both = sorted(set(ours) & set(theirs))
same = sum(abs(ours[b] - theirs[b]) < 1e-9 for b in both)
print(f"2. 10-year Treasury yield vs FRED (DGS10): {same} of {len(both)} days equal")
for b in [b for b in both if abs(ours[b] - theirs[b]) >= 1e-9][:5]:
    print(f"   {b}  TILLA {ours[b]}  FRED {theirs[b]}")

# 3. Block height: our own node's newest 10-minute bar against a public explorer.
d = get(f"/v1/{t}/node/10min", series="btc_blk_height", limit=1)
col = 1 + d["series"].index("btc_blk_height")
row = d["data"][-1]
tip = int(fetch("https://mempool.space/api/blocks/tip/height"))
print(f"3. Bitcoin block height: TILLA node {int(row[col])} at {row[0]} UTC, mempool.space now {tip}"
      f" ({tip - int(row[col])} block(s) since that bar)")
