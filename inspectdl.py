import json
lines=open("/tmp/dl.json").read().splitlines()
data=[l for l in lines if l.startswith("data:")][0]
d=json.loads(data[5:])
t=d["result"]["content"][0]["text"]
p=json.loads(t)
print(p.get("failed"))
