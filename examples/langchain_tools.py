"""TILLA market data as LangChain tools, so any LangChain agent can read prices, macro and history.

    pip install langchain-core
    set TILLA_API_KEY=tk_live_...      (free key: curl -X POST https://api.tillacrypto.com/v1/demo_key)
    python examples/langchain_tools.py

Pass the tools to any agent, e.g. `create_react_agent(model, TILLA_TOOLS)`.
"""
from langchain_core.tools import tool

from _tilla import get, tier


@tool
def tilla_latest(markets: str = "btc,eth", kind: str = "coins") -> dict:
    """Newest 1-minute close of each market on TILLA's clock.
    markets: comma-separated symbols, e.g. "btc,eth,sol" (kind="coins") or "NVDA,AAPL,SPY" (kind="stocks").
    Returns {"closes": {symbol: [UTC bar close, close]}}."""
    d = get(f"/v1/{tier()}/bars/1min", markets=markets, kind=kind, limit=200)
    last = {}
    for row in d["data"]:
        last[row[1]] = [row[0], row[5]]
    return {"closes": last}


@tool
def tilla_history(series: str, lane: str = "hour", limit: int = 48) -> dict:
    """Recent history of one or more TILLA series on one clock.
    series: comma-separated names, e.g. "eurusd_close,gold_close,ust_10y". lane: 1min, 5min, 10min, 30min, hour, daily,
    weekly, monthly or quarterly. limit: number of bars (max 5000). Returns {"series": [...], "rows": [[time, ...]]}."""
    d = get(f"/v1/{tier()}/raw/{lane}", series=series, limit=min(int(limit), 5000))
    return {"series": d["series"], "rows": d["data"][-int(limit):]}


TILLA_TOOLS = [tilla_latest, tilla_history]

if __name__ == "__main__":
    print(tilla_latest.invoke({"markets": "btc,eth,sol", "kind": "coins"}))
    print(tilla_latest.invoke({"markets": "NVDA,AAPL,SPY", "kind": "stocks"}))
    print(tilla_history.invoke({"series": "eurusd_close,gold_close", "lane": "hour", "limit": 3}))
