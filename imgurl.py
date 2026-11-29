import json
d=json.load(open("/tmp/resp.json"))
print(d["data"]["images"][0]["image"])
