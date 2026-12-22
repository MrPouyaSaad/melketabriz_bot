"""Isolated staging entry point. Never mounted by production."""
from pathlib import Path
import secrets
import hashlib
import time
import os
from fastapi import FastAPI, Request, Depends, Form, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy import create_engine
from ai_chat.web.ai_chat_tour_routes import install_scoped_tours
from ai_chat.core.ai_chat_crm_tours import Tours, AuthError

root = Path(os.environ["TOUR_TEST_DATA"])
static = Path('ai_chat/panels/superadmin/tour-demo')
base = os.environ["TOUR_TEST_PATH"]
origin = "https://dot-staging.advisor24.ir"
sessions = {}
invites = dict(line.split() for line in (root/'invites').read_text().splitlines())
db = create_engine("sqlite:///"+str(root/'camera.sqlite'))
with db.begin() as conn:
    for sql in Path('deploy/migrations/20261219_0001_ai_chat_crm_tours.sql').read_text().split(';'):
        if sql.strip():
            conn.exec_driver_sql(sql)
app = FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
app.state.tour_stitch_enabled = True


def same_site(request:Request):
    if request.headers.get('origin')!=origin and request.headers.get('sec-fetch-site')!='same-origin':
        raise HTTPException(403)


def scope(request:Request):
    session = sessions.get(request.cookies.get('__Secure-TourBC'))
    if not session or session[1]<time.time():
        raise HTTPException(403)
    return Tours(db,'camera-staging',session[0],root/'private',time.time)


@app.exception_handler(AuthError)
async def error(request,exc):
    return JSONResponse({'detail':exc.detail},status_code=exc.status_code)


@app.get('/enter/{code}')
def login(code:str):
    if code not in invites:
        raise HTTPException(403)
    return HTMLResponse(f"""<!doctype html><html dir=rtl lang=fa><meta charset=utf-8>
    <meta name=viewport content="width=device-width,initial-scale=1"><title>Advisor24</title>
    <body style="background:black;color:white;text-align:center;padding:30vh 20px 0">
    <p>تصاویر برای ساخت نمای ۳۶۰ در مرورگر و سرور آزمایشی خصوصی ذخیره می‌شوند.</p>
    <form method=post action="../login"><input type=hidden name=k value="{code}">
    <button id=enter style="font:18px Tahoma;padding:16px 30px;border-radius:28px">ورود به دوربین</button></form>""")


@app.post('/login',dependencies=[Depends(same_site)])
def enter(k:str=Form()):
    if k not in invites:
        raise HTTPException(403)
    sid = secrets.token_urlsafe(32)
    sessions[sid]=(invites[k],time.time()+43200)
    response=RedirectResponse(base+'capture.html',303)
    response.set_cookie('__Secure-TourBC',sid,max_age=43200,secure=True,httponly=True,samesite='lax',path=base)
    return response


install_scoped_tours(app,scope,same_site)


@app.get('/{name:path}')
def assets(name:str,tours=Depends(scope)):
    files=['capture.css','capture.js','vendor/psv.bundle.min.js','vendor/psv.bundle.css']
    if name=='capture.html':
        html=(static/name).read_text('utf8')
        for f in files:
            digest=hashlib.sha256((static/f).read_bytes()).hexdigest()[:16]
            html=html.replace(f+'?v=bc1',f).replace(f+'"',f+'?v='+digest+'"')
        owner=hashlib.sha256(tours.scope['owner'].encode()).hexdigest()[:20]
        return HTMLResponse(html.replace('<body>',f'<body data-scan="{owner}">'))
    if name not in files:
        raise HTTPException(404)
    return FileResponse(static/name)
