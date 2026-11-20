"""Local web entry point for the new platform layer."""

import uvicorn
from core.settings import WEB_HOST, WEB_PORT


if __name__ == "__main__":
    uvicorn.run("apps.web.main:app", host=WEB_HOST, port=WEB_PORT, reload=False)
