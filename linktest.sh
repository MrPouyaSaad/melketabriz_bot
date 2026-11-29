SESSION=$(curl -s -D /tmp/h.txt -o /dev/null -w "%{http_code}" "https://advisor24.ir/advisor24-mcp/mcp/" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}')
SID=$(grep -i "mcp-session-id" /tmp/h.txt | tr -d "\r" | awk "{print \$2}")
curl -s -o /dev/null "https://advisor24.ir/advisor24-mcp/mcp/" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: $SID" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'
echo "61933:"
curl -s "https://advisor24.ir/advisor24-mcp/mcp/" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: $SID" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_telegram_post_link","arguments":{"code":"61933"}}}'
echo
echo "99999:"
curl -s "https://advisor24.ir/advisor24-mcp/mcp/" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Mcp-Session-Id: $SID" -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_telegram_post_link","arguments":{"code":"99999"}}}'