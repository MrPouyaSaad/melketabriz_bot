p="/etc/nginx/sites-enabled/advisor24"
s=open(p).read()
s=s.replace("        try_files $uri =404;\n","")
open(p,"w").write(s)
print("done")
