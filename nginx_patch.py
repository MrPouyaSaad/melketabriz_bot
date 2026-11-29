p='/etc/nginx/sites-available/advisor24'
s=open(p).read()
loc='''    location /property-test/ {
        proxy_pass http://127.0.0.1:18081/;
        proxy_http_version 1.1;
        proxy_set_header Host System.Management.Automation.Internal.Host.InternalHost;
        proxy_set_header X-Real-IP ;
        proxy_set_header X-Forwarded-For ;
        proxy_set_header X-Forwarded-Proto ;
    }

'''
needle='    location / {\n        proxy_pass http://advisor24_web;'
assert needle in s, 'needle not found'
s=s.replace(needle, loc+needle, 1)
open(p,'w').write(s)
print('OK')

