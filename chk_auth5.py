import inspect
from mcp.server.fastmcp.server import FastMCP, Settings
print(Settings.__module__)
for name,f in Settings.model_fields.items():
    if "auth" in name.lower():
        print(name, f.annotation, f.default)
