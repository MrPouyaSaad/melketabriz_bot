from mcp.server.fastmcp import FastMCP
import inspect
print("run sig:", inspect.signature(FastMCP.run))
print("init sig:", inspect.signature(FastMCP.__init__))
