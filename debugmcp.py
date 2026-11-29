import os, json, urllib.request
os.environ["PROPERTY_LOOKUP_API_KEY"] = open("/opt/advisor24/property-test/.key").read().strip()
PROPERTY_API = "https://advisor24.ir/property-test/api/v1/properties"
req = urllib.request.Request(f"{PROPERTY_API}/61357")
req.add_header("Authorization", "Bearer " + os.environ["PROPERTY_LOOKUP_API_KEY"])
with urllib.request.urlopen(req, timeout=20) as r:
    d = json.loads(r.read())
print("images:", len(d["data"].get("images", [])))
