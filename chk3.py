try:
    import mcp
    print("MCP_OK", getattr(mcp, "__version__", "unknown"))
except Exception as e:
    print("MCP_FAIL", repr(e))
