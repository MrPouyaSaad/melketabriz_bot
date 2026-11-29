KEY=$(grep MCP_API_KEY /opt/advisor24/property-mcp/.env | cut -d= -f2)
SESSION=$(curl -s -D /tmp/hdr.txt -o /tmp/init.json -w "%{http_code}" "https://advisor24.ir/advisor24-mcp/mcp/" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}')
echo "init: $SESSION"
SID=$(grep -i "mcp-session-id" /tmp/hdr.txt | tr -d "\r" | awk "{print \$2}")
echo "session: $SID"
curl -s -o /tmp/tool.json -w "%{http_code}\n" "https://advisor24.ir/advisor24-mcp/mcp/" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: $SID" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_property","arguments":{"code":"61357"}}}'
python3 -c 'import json; d=json.load(open("/tmp/tool.json")); print("keys:", list(d.get("result",{}).get("content",[{}])[0].get("text","")[:80]))' 2>/dev/null
grep -o "images[^]]*]" /tmp/tool.json | head -1