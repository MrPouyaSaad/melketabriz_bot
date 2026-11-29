import inspect
from mcp.server.fastmcp.settings import Settings
print([f for f in Settings.model_fields if "auth" in f.lower()])
