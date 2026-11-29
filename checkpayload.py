import json
d=json.load(open("/tmp/payload.json"))
print("images:", len(d.get("images",[])), "share:", bool(d.get("share_template")))
