try:
    from mcp.server.fastmcp import FastMCP
    print("FAST_MCP_OK")
except Exception as e:
    print("FAST_MCP_FAIL", repr(e))
