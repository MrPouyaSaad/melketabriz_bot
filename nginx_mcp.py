p="/etc/nginx/sites-available/advisor24"
s=open(p).read()
loc="""    location /advisor24-mcp/ {
        proxy_pass http://127.0.0.1:18082/mcp/;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";
        chunked_transfer_encoding off;
        proxy_buffering off;
        proxy_cache off;
    }

"""
needle="    location / {\n        proxy_pass http://advisor24_web;"
assert needle in s
s=s.replace(needle, loc+needle, 1)
open(p,"w").write(s)
print("OK")