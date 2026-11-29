import json
d = json.load(open("/opt/advisor24/property-mcp/telegram_links.json"))
print(list(d.keys()))
