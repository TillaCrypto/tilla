"""A day of BTC and ETH 1-minute closes into a pandas DataFrame, with returns and their correlation.

    pip install pandas
    python examples/03_into_pandas.py
"""
from datetime import datetime, timedelta, timezone

import pandas as pd

from _tilla import get, tier

t = tier()
start = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")

rows, fields, nxt = [], None, start
while nxt:                                   # follow next_start until the window is complete
    d = get(f"/v1/{t}/bars/1min", markets="btc,eth", kind="coins", start=nxt, limit=5000)
    fields = fields or d["fields"]
    rows += d["data"]
    nxt = d["next_start"] if d["more"] else None

df = pd.DataFrame(rows, columns=["time", "sym"] + fields)
df["time"] = pd.to_datetime(df["time"])
closes = df.pivot(index="time", columns="sym", values="close")
ret = closes.pct_change().dropna()

print(closes.tail())
print(f"\n{len(closes)} bars, BTC/ETH 1-minute return correlation over the day: {ret.corr().iloc[0, 1]:.3f}")
