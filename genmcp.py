import secrets
pk = open("/opt/advisor24/property-test/.key").read().strip()
mk = secrets.token_hex(32)
open("/opt/advisor24/property-mcp/.env","w").write("PROPERTY_LOOKUP_API_KEY="+pk+"\nMCP_API_KEY="+mk+"\n")
print("OK")