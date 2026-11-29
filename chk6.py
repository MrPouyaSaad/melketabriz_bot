from mcp.server.fastmcp import FastMCP
m = FastMCP("x")
print([a for a in dir(m) if "http" in a.lower() or "app" in a.lower() or "run" in a.lower()])
