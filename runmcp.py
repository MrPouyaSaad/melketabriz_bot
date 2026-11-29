import os, json, urllib.request
os.environ["PROPERTY_LOOKUP_API_KEY"] = open("/opt/advisor24/property-test/.key").read().strip()
exec(open("/opt/advisor24/property-mcp/main.py").read().split("if __name__")[0])
r = get_property("61357")
print("images:", len(r["data"].get("images", [])))
