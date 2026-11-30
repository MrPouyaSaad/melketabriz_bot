"""Opt-in real Chabokan probe. Prints metrics only, never credentials or messages."""
import asyncio
import json
import time
import sys
import httpx


async def main():
    async with httpx.AsyncClient(base_url=sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8091', timeout=100, headers={'X-AI-Chat':'1'}) as client:
        response = await client.get('/ai-chat/session')
        response.raise_for_status()
        for question in ('سلام. بودجه خرید من ۱۰ میلیارد تومان است. فقط یک سؤال برای شناخت نیاز من بپرس.', 'بودجه‌ای که گفتم چقدر بود؟ فقط همان مبلغ را بگو.'):
            start = time.monotonic()
            chunks, first, modes, errors, status = 0, None, [], [], None
            async with client.stream('POST', '/ai-chat/messages', json={'message':question}) as stream:
                stream.raise_for_status()
                kind = None
                async for line in stream.aiter_lines():
                    if line.startswith('event: '): kind = line[7:]
                    if line.startswith('data: '):
                        data = json.loads(line[6:])
                        if kind == 'delta':
                            chunks += 1
                            if first is None: first = round(time.monotonic() - start, 3)
                        elif kind == 'mode': modes.append(data['mode'])
                        elif kind == 'error': errors.append('provider_or_transport_error')
                        elif kind == 'done': status = data['status']
            state = (await client.get('/ai-chat/session')).json()
            text = state['messages'][-1]['content']
            print(json.dumps({'modes':modes,'delta_events':chunks,'first_token_seconds':first,'duration_seconds':round(time.monotonic()-start,3),
                              'status':status,'errors':errors,'persisted_characters':len(text),'messages':len(state['messages']),
                              'budget_recalled':any(number in text for number in ('۱۰','10','ده'))}, ensure_ascii=True), flush=True)
            if status != 'complete': break


asyncio.run(main())
