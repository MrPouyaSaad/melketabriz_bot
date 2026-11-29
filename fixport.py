p="/opt/advisor24/property-mcp/main.py"
s=open(p).read()
s=s.replace('if __name__ == "__main__":\n    mcp.run(transport="streamable-http", host="127.0.0.1", port=18082)',
            'if __name__ == "__main__":\n    mcp.settings.host = "127.0.0.1"\n    mcp.settings.port = 18082\n    mcp.run(transport="streamable-http")')
open(p,"w").write(s)
print("OK")
