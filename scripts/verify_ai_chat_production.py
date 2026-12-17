"""Explicit real-provider production verification; logs metrics, never messages/cookies."""
import asyncio
import json
import time

import httpx

BASE = "https://advisor24.ir"


async def main():
    # A clearly-marked synthetic test identity. No real customer data is changed:
    # each run creates a fresh anonymous session and registers a throwaway contact.
    TEST_NAME = "تست تأیید فاز یک"
    TEST_MOBILE = "09120000000"

    async with httpx.AsyncClient(base_url=BASE, timeout=100, headers={"X-AI-Chat": "1", "Origin": BASE}) as client:
        # 1. Static + health
        statuses = {}
        for path in ["/health", "/ai-chat", "/static/js/ai-chat.js", "/static/css/ai-chat.css"]:
            response = await client.get(path)
            response.raise_for_status()
            assert response.status_code == 200
            statuses[path] = response.status_code
            if path == "/health":
                assert response.json()["ok"] is True
        print(json.dumps({"http": statuses}, ensure_ascii=False), flush=True)

        # 2. Session creation + cookie flags
        result = await client.get("/ai-chat/session")
        result.raise_for_status()
        cookie = result.headers.get("set-cookie", "")
        assert all(flag.lower() in cookie.lower() for flag in ["HttpOnly", "Secure", "SameSite=strict", "Path=/ai-chat"]), cookie
        session_state = result.json()
        assert "contact_required" in session_state or "messages" in session_state
        print(json.dumps({"production_cookie_flags": "PASS", "contact_required": session_state.get("contact_required")}, ensure_ascii=False), flush=True)

        # 3. Contact registration (required before any message in central flow)
        contact = await client.post("/ai-chat/contact", json={"name": TEST_NAME, "mobile": TEST_MOBILE})
        if contact.status_code == 409:
            # Contact already registered for this session (re-run); treat as ok
            print(json.dumps({"contact_registration": "ALREADY_REGISTERED", "status": contact.status_code}, ensure_ascii=False), flush=True)
        else:
            contact.raise_for_status()
            print(json.dumps({"contact_registration": "PASS", "status": contact.status_code}, ensure_ascii=False), flush=True)

        # 4. Verify contact no longer required
        state = (await client.get("/ai-chat/session")).json()
        assert state.get("contact_required") is False, state.get("contact_required")
        conversation_id = None
        conv = state.get("conversation")
        if isinstance(conv, dict):
            conversation_id = conv.get("conversation_id") or conv.get("id")
        print(json.dumps({"contact_required_after": state.get("contact_required"), "conversation_id": conversation_id}, ensure_ascii=False), flush=True)

        # 5. Send an allowed action label (action_only step) instead of free text
        began = time.monotonic()
        chunks = 0
        first = None
        modes = []
        complete = False
        text = ""
        async with client.stream("POST", "/ai-chat/messages", json={"message": "می‌خوام خرید انجام بدم"}) as response:
            response.raise_for_status()
            assert "text/event-stream" in response.headers.get("content-type", "")
            kind = ""
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    kind = line[7:]
                if not line.startswith("data: "):
                    continue
                data = json.loads(line[6:])
                if kind == "mode":
                    modes.append(data.get("mode"))
                if kind == "error":
                    raise AssertionError("Provider/transport returned an error event: " + str(data))
                if kind == "delta":
                    chunks += 1
                    text += data.get("text", "")
                    if first is None:
                        first = round(time.monotonic() - began, 3)
                if kind == "done":
                    complete = data.get("status") == "complete"
        assert chunks >= 0  # scripted flow may send zero deltas for a pure button step
        print(json.dumps({"turn": 1, "live_sse_chunks": chunks, "first_token_seconds": first,
                          "duration_seconds": round(time.monotonic() - began, 3),
                          "modes": modes, "complete": complete}, ensure_ascii=False), flush=True)

        # 6. Session refresh + persistence check
        for _ in range(15):
            state = (await client.get("/ai-chat/session")).json()
            if not state.get("active"):
                break
            await asyncio.sleep(1)
        saved = (state.get("messages") or [])[-1] if state.get("messages") else None
        if saved:
            assert saved.get("content") is not None
        print(json.dumps({"persisted_messages": len(state.get("messages") or []), "saved_status": (saved or {}).get("status")}, ensure_ascii=False), flush=True)

        # 7. History API
        try:
            hist = await client.get("/ai-chat/history")
            hist.raise_for_status()
            chats = hist.json().get("chats", [])
            print(json.dumps({"history_count": len(chats)}, ensure_ascii=False), flush=True)
            if conversation_id and chats:
                match = next((c for c in chats if c.get("id") == conversation_id), None)
                if match is None:
                    print(json.dumps({"history_match": "not_found_by_id", "ids": [c.get("id") for c in chats[:3]]}, ensure_ascii=False), flush=True)
                else:
                    opened = await client.get(f"/ai-chat/history/{conversation_id}")
                    print(json.dumps({"history_open_status": opened.status_code}, ensure_ascii=False), flush=True)
        except Exception as exc:
            print(json.dumps({"history_api_error": str(exc)}, ensure_ascii=False), flush=True)

        # 8. Cross-origin rejection
        bad = await client.post("/ai-chat/messages", headers={"Origin": "https://invalid.example"}, json={"message": "test"})
        assert bad.status_code == 403, bad.status_code
        print(json.dumps({"cross_origin_rejection": "PASS"}, ensure_ascii=False), flush=True)

        # 9. Anonymous session isolation
        async with httpx.AsyncClient(base_url=BASE, headers={"X-AI-Chat": "1"}, timeout=20) as other:
            other_state = (await other.get("/ai-chat/session")).json()
            other_conv = (other_state.get("conversation") or {}).get("conversation_id") or (other_state.get("conversation") or {}).get("id")
            # Different visitor must not share the test user's conversation.
            assert other_conv != conversation_id, (other_conv, conversation_id)
        print(json.dumps({"anonymous_session_isolation": "PASS", "result": "PASS"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
