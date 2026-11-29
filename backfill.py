import json, os
codes = ["61357","55230","61933","52666"]
d = {}
for c in codes:
    d[c] = {"code": c, "status": "published_link_unknown", "channel": "@ahmadi_melketabriz", "message_ids": [], "telegram_post_url": None, "published_at": None}
p = "/opt/advisor24/property-mcp/telegram_links.json"
if not os.path.exists(p):
    open(p, "w").write(json.dumps(d, indent=2))
    print("created")
else:
    print("exists, skip")
