"""Read only public model pricing metadata; never print headers or credentials."""
import json
import os
from pathlib import Path
import httpx
from dotenv import load_dotenv
from core.content_creation_provider import MODEL, CHAT_URL


def main():
    root=Path(__file__).resolve().parents[1]
    load_dotenv(root/'.env',override=False)
    key=os.getenv('CONTENT_CREATION_API_KEY','').strip()
    assert key, 'Content credential unavailable'
    report={'credential_available':True,'model':MODEL,'endpoint':CHAT_URL.rsplit('/',2)[0]+'/models'}
    try:
        response=httpx.get(report['endpoint'],headers={'Authorization':'Bearer '+key},timeout=20,follow_redirects=False)
        report['http_status']=response.status_code
        if response.status_code==200:
            data=response.json()
            models=data.get('data',[]) if isinstance(data,dict) else []
            match=next((item for item in models if isinstance(item,dict) and item.get('id')==MODEL),{})
            report['model_present']=bool(match)
            report['pricing']=match.get('pricing')
            report['currency']=match.get('currency')
    except Exception as error:
        report['error_type']=type(error).__name__
    target=root/'artifacts/content-creator-v3/pricing-probe.json'
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__':
    main()
