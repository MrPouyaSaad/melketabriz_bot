import os
from fastapi import FastAPI
from apps.web.property_api_routes import register_property_api_routes

app = FastAPI(docs_url=None, redoc_url=None)
register_property_api_routes(app)

