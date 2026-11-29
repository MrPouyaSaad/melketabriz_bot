p="/opt/advisor24/property-mcp/main.py"
s=open(p).read()
s=s.replace("from fastmcp import FastMCP", "from mcp.server.fastmcp import FastMCP")
open(p,"w").write(s)
print("OK")