"""Explicit real-provider production verification; logs metrics, never messages/cookies."""
import asyncio
import json
import time

import httpx

BASE = 'https://advisor24.ir'


async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=100, headers={'X-AI-Chat':'1','Origin':BASE}) as client:
        statuses={}
        for path in ['/health','/ai-chat','/static/js/ai-chat.js','/static/css/ai-chat.css']:
            response=await client.get(path)
            response.raise_for_status()
            assert response.status_code==200
            statuses[path]=response.status_code
            if path=='/health': assert response.json()['ok'] is True
        result=await client.get('/ai-chat/session'); result.raise_for_status()
        cookie=result.headers.get('set-cookie','')
        assert all(flag.lower() in cookie.lower() for flag in ['HttpOnly','Secure','SameSite=strict','Path=/ai-chat'])
        print(json.dumps({'http':statuses,'production_cookie_flags':'PASS'}),flush=True)
        for index,question in enumerate(['سلام. بودجه من ۱۰ میلیارد تومان است. برای خرید خانه در تبریز فقط یک سؤال کوتاه بپرس.','بودجه‌ای که گفتم چقدر بود؟ فقط همان مبلغ را بگو.','درباره مراحل بررسی سند و خرید آپارتمان در تبریز با جزئیات توضیح بده.']):
            began=time.monotonic(); chunks=0; first=None; modes=[]; complete=False; text=''
            async with client.stream('POST','/ai-chat/messages',json={'message':question}) as response:
                response.raise_for_status()
                assert 'text/event-stream' in response.headers.get('content-type','')
                kind=''
                async for line in response.aiter_lines():
                    if line.startswith('event: '):kind=line[7:]
                    if not line.startswith('data: '):continue
                    data=json.loads(line[6:])
                    if kind=='mode':modes.append(data['mode'])
                    if kind=='error':raise AssertionError('Provider/transport returned an error event')
                    if kind=='delta':
                        chunks+=1;text+=data['text']
                        if first is None:first=round(time.monotonic()-began,3)
                        if index==2:break  # Close the live response to test actual disconnect cleanup.
                    if kind=='done':complete=data['status']=='complete'
            assert chunks>0 and 'stream' in modes
            if index<2:assert complete and chunks>1
            for _ in range(15):
                state=(await client.get('/ai-chat/session')).json()
                if not state['active']:break
                await asyncio.sleep(1)
            assert not state['active']
            saved=state['messages'][-1]
            assert saved['content'] and saved['content'].startswith(text)
            if index==1:assert any(v in text for v in ['۱۰','10','ده'])
            if index==2:assert saved['status']=='interrupted'
            print(json.dumps({'turn':index+1,'live_sse_chunks':chunks,'first_token_seconds':first,'duration_seconds':round(time.monotonic()-began,3),
                              'persisted_messages':len(state['messages']),'saved_status':saved['status'],
                              'context_verified':index==1,'disconnect_cleanup_verified':index==2}),flush=True)
        bad=await client.post('/ai-chat/messages',headers={'Origin':'https://invalid.example'},json={'message':'test'})
        assert bad.status_code==403
        async with httpx.AsyncClient(base_url=BASE,headers={'X-AI-Chat':'1'},timeout=20) as other:
            assert (await other.get('/ai-chat/session')).json()['messages']==[]
        print(json.dumps({'cross_origin_rejection':'PASS','anonymous_session_isolation':'PASS','result':'PASS'}),flush=True)


if __name__=='__main__':asyncio.run(main())
