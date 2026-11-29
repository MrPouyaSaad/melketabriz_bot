import os, json, urllib.request
lines = open("/opt/advisor24/property-mcp/.env").read().splitlines()
tok = [l.split("=",1)[1] for l in lines if l.startswith("TELEGRAM_BOT_TOKEN=")][0]
r = json.loads(urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getMe").read())
print("bot:", r["result"]["username"], r["result"]["id"])
