import os, json, time, uuid, sys
from fastapi import FastAPI, HTTPException
from dotenv import load_dotenv
load_dotenv()
app = FastAPI()
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, "/opt/advisor24/production/current")
import httpx
from property_images import download_property_images

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/payload/{code}")
def payload(code: str):
    if not code.isdigit() or not (3 <= len(code) <= 32):
        raise HTTPException(400, "invalid code")
    from bot.api_client import fetch_property_by_code
    # Price captions must use the current published source record, not a cached
    # code lookup that may still contain an old price.
    prop = fetch_property_by_code(code, force_refresh=True)
    if not prop or prop.get("source_unavailable"):
        raise HTTPException(502, "property unavailable")
    # share template
    share = None
    try:
        r = httpx.get(f"https://arus-api.melketabriz.ir/api/apu/properties/share/by-code/{code}", timeout=10)
        if r.status_code == 200:
            data = r.json()
            if data.get("status") == "success":
                share = (data.get("data") or {}).get("template")
    except Exception:
        share = None
    # download & cache images
    try:
        m = download_property_images(code)
    except Exception as e:
        raise HTTPException(502, f"image preparation failed: {e}")
    urls = [i["public_url"] for i in m.get("images", [])]
    if not urls:
        raise HTTPException(502, "no images prepared")
    # verify files exist
    from pathlib import Path
    for u in urls:
        fname = u.rsplit("/", 1)[-1]
        p = Path("/opt/advisor24/property-media") / code / fname
        if not p.exists():
            raise HTTPException(502, "image file missing")
    return {
        "schema_version": 1,
        "code": code,
        "property": prop,
        "share_template": share,
        "images": urls,
        "requested_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "operation_id": str(uuid.uuid4()),
    }
