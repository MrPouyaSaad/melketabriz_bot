import os
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from publisher import publish, preview, get_bot_info, check_channel_access

app = FastAPI()

class PubReq(BaseModel):
    code: str
    caption: str | None = None
    dry_run: bool | None = None

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/bot")
def bot():
    return get_bot_info()

@app.get("/channel")
def channel():
    return {"access": check_channel_access()}

@app.get("/preview/{code}")
def do_preview(code: str):
    try:
        return preview(code)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/publish")
def do_publish(req: PubReq):
    try:
        return publish(req.code, req.caption, req.dry_run)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8090)
