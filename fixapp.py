p="/opt/advisor24/property-mcp/main.py"
s=open(p).read()
s=s.replace("app = Starlette(routes=[Mount(\"/mcp\", app=mcp.http_app())], middleware=[Middleware(AuthMiddleware)])",
            "app = Starlette(routes=[Mount(\"/mcp\", app=mcp.streamable_http_app())], middleware=[Middleware(AuthMiddleware)])")
open(p,"w").write(s)
print("OK")
