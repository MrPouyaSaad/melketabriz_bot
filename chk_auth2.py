from mcp.server.fastmcp.settings import Settings
for name, f in Settings.model_fields.items():
    if "auth" in name.lower():
        print(name, f.annotation)
