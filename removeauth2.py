import re
p="/etc/nginx/sites-available/advisor24"
s=open(p).read()
s=re.sub(r'        if \(\$http_authorization != "Bearer [^"]+"\) \{ return 401; \}\n', "", s)
open(p,"w").write(s)
print("OK")