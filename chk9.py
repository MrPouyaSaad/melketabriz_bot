import inspect, mcp.server.fastmcp.server as s
src=inspect.getsource(s.FastMCP.__init__)
for line in src.splitlines():
    if "auth settings" in line or "auth=" in line or "token_verifier" in line:
        print(line)
