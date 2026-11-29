key = open("/opt/advisor24/property-mcp/.env").read().split("MCP_API_KEY=")[1].strip()
p = "/etc/nginx/sites-available/advisor24"
s = open(p).read()
old = "    location /advisor24-mcp/ {\n        proxy_pass http://127.0.0.1:18082/mcp/;"
new = "    location /advisor24-mcp/ {\n        if ($http_authorization != \"Bearer " + key + "\") { return 401; }\n        proxy_pass http://127.0.0.1:18082/mcp/;"
assert old in s
s = s.replace(old, new, 1)
open(p, "w").write(s)
print("OK")
