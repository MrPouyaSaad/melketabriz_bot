try:\n    import mcp\n    print('MCP_OK', getattr(mcp, '__version__', 'unknown'))\nexcept Exception as e:\n    print('MCP_FAIL', repr(e))\n
