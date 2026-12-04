"""TILLA market data as Haystack tools, through the hosted MCP server.

    pip install haystack-ai mcp-haystack
    python examples/haystack_tools.py

The check below needs no key. For prices, the agent calls tilla_free_key (no account) or you pass your own key.
Give the toolset to any Haystack agent: Agent(chat_generator=..., tools=tilla_tools()).
"""
from haystack_integrations.tools.mcp import MCPToolset, StreamableHttpServerInfo

TOOLS = ["tilla_about", "tilla_status", "tilla_free_key", "tilla_inventory", "tilla_search", "tilla_latest", "tilla_window"]


def tilla_tools() -> MCPToolset:
    tools = MCPToolset(server_info=StreamableHttpServerInfo(url="https://mcp.tillacrypto.com/mcp"),
                       tool_names=TOOLS, invocation_timeout=60)
    tools.warm_up()
    return tools


if __name__ == "__main__":
    tools = {t.name: t for t in tilla_tools()}
    print(sorted(tools))
    print(tools["tilla_status"].invoke())
