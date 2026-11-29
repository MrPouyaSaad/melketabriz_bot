KEY=$(cat /opt/advisor24/property-test/.key)
curl -s -o /tmp/resp2.json -w "%{http_code}\n" "https://advisor24.ir/property-test/api/v1/properties/61357" -H "Authorization: Bearer $KEY"
python3 -c 'import json; d=json.load(open("/tmp/resp2.json")); print("images:", len(d.get("data",{}).get("images",[])))'