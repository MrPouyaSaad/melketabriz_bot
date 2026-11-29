import mcp.server.fastmcp.settings as s
print([f for f in s.__dict__ if "auth" in f.lower()])
