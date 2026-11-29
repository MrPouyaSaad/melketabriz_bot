p = "/etc/nginx/sites-available/advisor24"
lines = open(p).read().splitlines()
out = []
for ln in lines:
    s = ln.strip()
    if s.startswith("proxy_set_header Host"):
        out.append("        proxy_set_header Host $host;")
    elif s.startswith("proxy_set_header X-Real-IP"):
        out.append("        proxy_set_header X-Real-IP $remote_addr;")
    elif s.startswith("proxy_set_header X-Forwarded-For"):
        out.append("        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;")
    elif s.startswith("proxy_set_header X-Forwarded-Proto"):
        out.append("        proxy_set_header X-Forwarded-Proto $scheme;")
    else:
        out.append(ln)
open(p, "w").write("\n".join(out) + "\n")
print("OK")