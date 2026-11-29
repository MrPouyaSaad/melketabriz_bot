p="/etc/nginx/sites-enabled/advisor24"
s=open(p).read()
block="""    location /property-media/ {
        alias /opt/advisor24/property-media/;
        autoindex off;
        types { image/jpeg jpg; image/png png; image/webp webp; }
        add_header Cache-Control "public, max-age=604800";
        try_files $uri =404;
    }
"""
if "/property-media/" not in s:
    s=s.replace("    location /advisor24-mcp/", block+"    location /advisor24-mcp/", 1)
open(p,"w").write(s)
print("done")
