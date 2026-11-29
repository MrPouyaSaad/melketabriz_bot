p="/opt/advisor24/property-mcp/main.py"
s=open(p).read()
# remove imports
s=s.replace("from mcp.server.auth.provider import TokenVerifier, AccessToken\n", "")
# remove verifier class
s=s.replace('''class SimpleVerifier(TokenVerifier):
    async def verify_token(self, token: str):
        if token == MCP_KEY:
            return AccessToken(token=token, client_id="chatgpt-work", scopes=["mcp"])
        return None

''', "")
# remove token_verifier arg
s=s.replace('mcp = FastMCP("advisor24-property", token_verifier=SimpleVerifier())', 'mcp = FastMCP("advisor24-property")')
open(p,"w").write(s)
print("OK")
