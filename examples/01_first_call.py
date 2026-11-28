"""Your first call: the last ten 1-minute bars of Bitcoin and Ether.

    python examples/01_first_call.py
"""
from _tilla import get, tier

t = tier()
d = get(f"/v1/{t}/bars/1min", markets="btc,eth", kind="coins", limit=10)

print(f"tier {t} - {d['rows']} bars - fields: {', '.join(d['fields'])}")
for row in d["data"]:                         # [time (UTC, bar close), symbol, open, high, low, close, volume, ...]
    print(row[0], f"{row[1]:<9}", "close", row[5])
