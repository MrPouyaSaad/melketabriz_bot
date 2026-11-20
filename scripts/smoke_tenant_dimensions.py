"""Read-only/live-safe checks for tenant dimensions and external runtime policy."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apps.web.main import app


def main() -> None:
    with TestClient(app) as client:
        login = client.post("/api/login", json={"username": "smoke-admin", "password": "smoke-admin-password"})
        assert login.status_code == 200
        page = client.get("/admin/bots")
        assert page.status_code == 200
        for bot_id in ("tenant_001", "sales_bot", "test_bot", "test_sales_bot"):
            assert bot_id in page.text
        assert "advisor24ir_bot" in page.text
        assert "ثبت اجرای بیرونی" in page.text or "اجرای بیرونی" in page.text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        client.cookies.set("advisor24_csrf", csrf)
        blocked = client.post("/api/admin/bots/tenant_001/runtime/start", data={"csrf_token": csrf}, follow_redirects=False)
        assert blocked.status_code == 409

        owner = TestClient(app)
        assert owner.post("/api/login", json={"username": "smoke-owner", "password": "smoke-owner-password"}).status_code == 200
        assert owner.get("/admin/bots").status_code == 403
        owner.close()
    print("TENANT_DIMENSIONS_SMOKE: PASS")


if __name__ == "__main__":
    main()
