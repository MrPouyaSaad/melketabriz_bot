"""Independent Divar public-listing collector foundation.

This package is intentionally isolated from the runtime, bots, CRM and the
pricing engine. It only models, queues and monitors collection of public,
authorized Divar search result and detail pages. It never bypasses access
limits and stops safely on any access restriction.
"""
from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"