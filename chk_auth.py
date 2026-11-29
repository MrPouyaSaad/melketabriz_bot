import inspect
from mcp.server.fastmcp import FastMCP
src = inspect.getsource(FastMCP.__init__)
for line in src.splitlines():
    if "auth" in line.lower():
        print(line)
