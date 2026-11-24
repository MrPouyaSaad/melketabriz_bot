"""Disposable local-only catalog UI preview; never starts a bot worker."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="advisor24-catalog-v3-ui-") as temporary:
        root = Path(temporary)
        os.environ.update(
            DATABASE_URL=f"sqlite:///{(root / 'preview.db').as_posix()}",
            CATALOG_STORAGE_ROOT=str(root / "catalogs"),
            BOT_DATA_DIR=str(root),
            APP_BASE_URL="http://127.0.0.1:8098",
            APP_SECRET_KEY="isolated-catalog-v3-preview-key",
            ADMIN_LOGIN_PATH="/login",
            BOT_MOCK_DATA="1",
        )
        from core.db import init_db, session_scope
        from core.feature_flags import set_feature
        from core.models import BaleBotIdentity, Owner, Tenant
        from core.security import hash_password
        from apps.web import main as web

        init_db()
        with session_scope() as db:
            owner = Owner(username="catalog-preview", display_name="مدیر نمایشی", role="superadmin",
                          password_hash=hash_password("catalog-preview-only-2026"))
            db.add(owner); db.flush()
            tenant = Tenant(bot_id="catalog_preview", display_name="دستیار مشاور نمونه", bot_type="advisor",
                            owner_id=owner.id, environment="test", execution_mode="external",
                            config_json=json.dumps({"advisor_name":"مشاور نمونه", "advisor_phone":"09120000000",
                                                    "environment":"test", "execution_mode":"external"}))
            db.add(tenant); db.flush()
            db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id="9900001",
                                   username="catalog_preview_example", display_name="دستیار مشاور نمونه"))
            set_feature(db, tenant, "property_pdf", True, owner.id)
        web.area_options_for_bot = lambda bot_id: {"areas":[], "cached":True, "last_valid_at":None}
        web.validate_source_area_ids = lambda bot_id, ids: ids
        from core import property_catalog
        from core.property_selection import SelectedProperty, SelectionResult

        examples = tuple(SelectedProperty(
            code=str(48003 + index), title="آپارتمان نمونه در ولیعصر", city="تبریز", area_name="ولیعصر",
            price=43_680_000_000, price_per_square_meter=250_000_000,
            area=1200, rooms=3, building_age=5, construction_year=None, floor=2,
            amenities="پارکینگ، آسانسور، انباری", description="نمونهٔ محلی برای بررسی پیش‌نمایش PDF.",
            primary_image=None, advertisement_url=None, parking=True, elevator=True,
        ) for index in range(9))

        def fixture_selection(request):
            raw = request.get("codes") or ""
            codes = [part for part in str(raw).replace("،", ",").replace("\n", ",").split(",") if part.strip()]
            selected = tuple(item for item in examples if item.code in codes)
            return asdict(SelectionResult("catalog_preview", "codes", 1, 24,
                          tuple(codes), selected, (), (), (), False, True,
                          "isolated_ui_fixture", {"source_id":"isolated_ui_fixture"}))

        property_catalog._run_selection = fixture_selection
        import uvicorn
        uvicorn.run(web.app, host="127.0.0.1", port=8098, log_level="warning")


if __name__ == "__main__":
    main()
