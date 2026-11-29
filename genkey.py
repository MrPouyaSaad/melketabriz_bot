import secrets
k = secrets.token_hex(32)
open('/opt/advisor24/property-test/.key','w').write(k)
open('/opt/advisor24/property-test/.env','w').write('PROPERTY_LOOKUP_API_KEY=' + k + chr(10))
print('OK')

