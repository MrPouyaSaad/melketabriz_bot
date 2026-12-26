"""Isolated local entry point: does not initialize the platform or bots."""
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from ai_chat.web.ai_chat_routes import ROOT, router
from apps.web.central_customer_routes import public as central_public
from core.web_observability import install_observability

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
app = FastAPI(title="Advisor24 AI Chat", docs_url=None, redoc_url=None, openapi_url=None)
install_observability(app)
app.include_router(router)
app.include_router(central_public)
_WEB_IMAGES_ROOT = Path(__file__).resolve().parents[2] / "assets" / "images" / "web"
if (_WEB_IMAGES_ROOT / "media").is_dir():
    app.mount("/static/media", StaticFiles(directory=str(_WEB_IMAGES_ROOT / "media")), name="static-media")
if (_WEB_IMAGES_ROOT / "pwa").is_dir():
    app.mount("/static/pwa", StaticFiles(directory=str(_WEB_IMAGES_ROOT / "pwa")), name="static-pwa")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
