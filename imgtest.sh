KEY=$(cat /opt/advisor24/property-test/.key)
curl -s -o /tmp/resp.json -w "%{http_code}\n" "http://127.0.0.1:18081/api/v1/properties/61357" -H "Authorization: Bearer $KEY"
python3 -c 'import json; d=json.load(open("/tmp/resp.json")); print("images:", len(d.get("data",{}).get("images",[])))'