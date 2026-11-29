import os, json, urllib.request
from mcp.server.auth.provider import TokenVerifier, AccessToken
from mcp.server.fastmcp import FastMCP

PROPERTY_API = "https://advisor24.ir/property-test/api/v1/properties"
PROPERTY_KEY = os.environ["PROPERTY_LOOKUP_API_KEY"]
MCP_KEY = os.environ["MCP_API_KEY"]

class SimpleVerifier(TokenVerifier):
    async def verify_token(self, token: str):
        if token == MCP_KEY:
            return AccessToken(token=token, client_id="chatgpt-work", scopes=["mcp"])
        return None

mcp = FastMCP("advisor24-property", token_verifier=SimpleVerifier())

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
    return _call(f"/{code}")

@mcp.tool()
def get_properties_batch(codes: list[str]) -> dict:
    if len(codes) > 5:
        raise ValueError("max 5 codes")
    return _call("/batch", method="POST", data={"codes": codes})

if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="127.0.0.1", port=18082)