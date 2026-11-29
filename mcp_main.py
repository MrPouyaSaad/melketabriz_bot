import os, json, urllib.request
from fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Mount
import uvicorn

PROPERTY_API = "https://advisor24.ir/property-test/api/v1/properties"
PROPERTY_KEY = os.environ["PROPERTY_LOOKUP_API_KEY"]
MCP_KEY = os.environ["MCP_API_KEY"]

mcp = FastMCP("advisor24-property")

def _call(path, method="GET", data=None):
    url = f"{PROPERTY_API}{path}"
    req = urllib.request.Request(url, method=method)
    req.add_header("Authorization", f"Bearer {PROPERTY_KEY}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(data).encode()
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())

@mcp.tool()
def get_property(code: str) -> dict:
    """Get a single published property by code."""
    return _call(f"/{code}")

@mcp.tool()
def get_properties_batch(codes: list[str]) -> dict:
    """Get up to 5 published properties by codes."""
    if len(codes) > 5:
        raise ValueError("max 5 codes")
    return _call("/batch", method="POST", data={"codes": codes})

class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/mcp"):
            auth = request.headers.get("authorization", "")
            if not auth.lower().startswith("bearer ") or auth[7:].strip() != MCP_KEY:
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

app = Starlette(routes=[Mount("/mcp", app=mcp.http_app())], middleware=[Middleware(AuthMiddleware)])

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=18082)