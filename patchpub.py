p="/etc/nginx/sites-enabled/advisor24"
s=open(p).read()
block="    location /property-publish/ {\n        proxy_pass http://127.0.0.1:18083/;\n        proxy_set_header Host $host;\n    }\n"
if "/property-publish/" not in s:
    s=s.replace("    location /advisor24-mcp/", block+"    location /advisor24-mcp/", 1)
open(p,"w").write(s)
print("done")
