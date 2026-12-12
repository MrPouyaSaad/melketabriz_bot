"""Isolated local entry point: does not initialize the platform or bots."""
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from apps.web.ai_chat_routes import ROOT, router
from apps.web.central_customer_routes import public as central_public

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
app = FastAPI(title="Advisor24 AI Chat", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)
app.include_router(central_public)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
