"""Single runtime version source for the web process and centrally launched bots."""

import os


ADVISOR24_VERSION = os.getenv("ADVISOR24_VERSION", "advisor24-20261119.1").strip() or "unknown"
