import json
lines=open("/tmp/tool.json").read().splitlines()
data=[l for l in lines if l.startswith("data:")][0]
d=json.loads(data[5:])
t=d["result"]["content"][0]["text"]
p=json.loads(t)
print("keys:", list(p.keys()))
print("images:", len(p.get("images",[])))
print("first:", p.get("images",[{}])[0] if p.get("images") else None)
