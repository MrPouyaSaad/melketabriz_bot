echo "NO AUTH:"
curl -s -o /dev/null -w "%{http_code}\n" "https://advisor24.ir/advisor24-mcp/mcp/" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}'
KEY=$(grep MCP_API_KEY /opt/advisor24/property-mcp/.env | cut -d= -f2)
echo "WITH AUTH:"
curl -s -o /tmp/mcpinit.json -w "%{http_code}\n" "https://advisor24.ir/advisor24-mcp/mcp/" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}'
head -c 200 /tmp/mcpinit.json