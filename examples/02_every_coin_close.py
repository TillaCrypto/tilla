"""Coins and stocks side by side: the newest 1-minute close of each market you name.

    python examples/02_every_coin_close.py
    python examples/02_every_coin_close.py btc,eth,sol NVDA,AAPL,SPY
"""
import sys

from _tilla import get, tier

coins = sys.argv[1] if len(sys.argv) > 1 else "btc,eth,sol,xrp"
stocks = sys.argv[2] if len(sys.argv) > 2 else "SPY,QQQ,NVDA,AAPL"
t = tier()
for kind, markets in (("coins", coins), ("stocks", stocks)):
    d = get(f"/v1/{t}/bars/1min", markets=markets, kind=kind, limit=200)
    last = {}
    for row in d["data"]:                     # rows run oldest -> newest: keep each market's newest close
        last[row[1]] = (row[0], row[5])
    print(f"{kind}:")
    for sym, (time, close) in sorted(last.items()):
        print(f"  {sym:<10} {close:>14}   at {time} UTC")
