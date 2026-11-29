curl -s -o /tmp/localinit4.json -w "%{http_code}\n" "http://127.0.0.1:18082/mcp/" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}'
cat /tmp/localinit4.json