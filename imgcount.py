import json
d=json.load(open("/tmp/tool.json"))
t=d["result"]["content"][0]["text"]
p=json.loads(t)
print("images:", len(p.get("images", [])))
