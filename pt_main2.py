import sys, importlib.util, os
sys.path.insert(0, '/opt/advisor24/production/current')
spec = importlib.util.spec_from_file_location('par', '/opt/advisor24/property-test/property_api_routes.py')
par = importlib.util.module_from_spec(spec)
spec.loader.exec_module(par)
from fastapi import FastAPI
app = FastAPI(docs_url=None, redoc_url=None)
par.register_property_api_routes(app)

