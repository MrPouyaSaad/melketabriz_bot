"""Local web entry point for the new platform layer."""

import uvicorn
import os
from core.settings import WEB_HOST, WEB_PORT


if __name__ == "__main__":
    uvicorn.run("apps.web.main:app", host=WEB_HOST, port=WEB_PORT, reload=False,
                access_log=False,  # launch challenges must not enter query-string logs
                proxy_headers=True, forwarded_allow_ips=os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1,::1"))
