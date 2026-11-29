import json
d=json.load(open("/tmp/p61933.json"))
print("images:", len(d.get("images",[])))
print("first:", d.get("images",[])[0] if d.get("images") else None)
