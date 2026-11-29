try:
    import mcp
    from mcp.server.fastmcp import FastMCP
    print("OK", mcp.__version__)
except Exception as e:
    print("FAIL", repr(e))
