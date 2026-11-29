p="/etc/nginx/sites-available/advisor24"
s=open(p).read()
old='''    location /advisor24-mcp/ {
        if ($http_authorization != "Bearer XXX") { return 401; }
        proxy_pass http://127.0.0.1:18082/mcp/;'''
# generic remove if line
import re
s=re.sub(r'        if \(\$http_authorization != "Bearer [^"]+"\) \{ return 401; \}\n', '', s)
open(p,"w").write(s)
print("OK")