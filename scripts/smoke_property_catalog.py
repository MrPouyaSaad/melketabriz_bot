"""Real PDF rendering, private API and mocked Bale delivery; temporary DB only."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import sys
import tempfile
import unittest
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="advisor24-catalog-tests-")
DATA = Path(TEMP.name)
os.environ.update(DATABASE_URL=f"sqlite:///{(DATA / 'test.db').as_posix()}",
                  CATALOG_STORAGE_ROOT=str(DATA / "private"), BOT_DATA_DIR=str(DATA),
                  BOT_RUNTIME_ID="catalog_a", APP_SECRET_KEY="catalog-tests-only",
                  APP_BASE_URL="http://testserver")

from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from core.db import Base, engine, init_db, session_scope
from core.models import AdminAudit, BaleBotIdentity, CatalogSettings, Owner, PropertyCatalog, Tenant
from core.feature_flags import set_feature
from core.security import issue_csrf, issue_session
from core.settings import CSRF_COOKIE, SESSION_COOKIE
from core import property_catalog as catalog
from core.catalog_config import CatalogOptions, catalog_grid
from core.catalog_render import CatalogLayoutError, render, shaped, catalog_number
from core.catalog_media import approved_image_url, raster_bytes, primary_image
from core.property_selection import SelectedProperty, SelectionResult
from core import property_selection
from apps.web import main as web
from bot import callbacks, handler, send
from bot.flows import catalog as flow
from bot.state import UserState, get_state, user_state


def prop(code="48003", **changes):
    values = dict(code=code, title="آپارتمان روشن در ولیعصر — A24", city="تبریز",
         area_name="ولیعصر", price=28_000_000_000, price_per_square_meter=180_000_000,
         area=156, rooms=3, building_age=None, construction_year=1402, floor=2,
         amenities="پارکینگ، آسانسور، انباری", description="نورگیر و خوش‌نقشه با دسترسی مناسب. " * 25,
         primary_image=None, advertisement_url=f"https://www.melketabriz.com/p/{code}",
         parking=True, elevator=True)
    values.update(changes)
    return SelectedProperty(**values)


def selection(properties=None, missing=(), invalid=(), errors=()):
    properties = properties if properties is not None else [prop()]
    return asdict(SelectionResult("catalog_a", "codes", 1, 24,
           tuple([item.code for item in properties] + list(missing) + list(invalid)),
           tuple(properties), tuple(missing), tuple(invalid), tuple(errors),
           False, not errors, "adapter_cache_or_source", {"source_id": "fixture"}))


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        with session_scope() as db:
            owners = [Owner(username="catalog-owner-a", role="owner", display_name="مهندس احمدی", password_hash="unused"),
                      Owner(username="catalog-owner-b", role="owner", display_name="مشاور دوم", password_hash="unused"),
                      Owner(username="catalog-admin", role="superadmin", password_hash="unused")]
            db.add_all(owners); db.flush()
            cls.owner_id, cls.other_id, cls.admin_id = [o.id for o in owners]
            a = Tenant(bot_id="catalog_a", display_name="دفتر مهندس احمدی", bot_type="advisor",
                       owner_id=cls.owner_id, config_json=json.dumps({"advisor_phone": "09120000000"}))
            b = Tenant(bot_id="catalog_b", display_name="دفتر دوم", bot_type="advisor", owner_id=cls.other_id)
            db.add_all([a, b]); db.flush()
            cls.tenant_id = a.id
            db.add(BaleBotIdentity(tenant_id=a.id, bale_bot_id="test-only", username="advisor_fixture", display_name="نمونه"))
            set_feature(db, a, "property_pdf", True, cls.admin_id)
            set_feature(db, b, "property_pdf", True, cls.admin_id)

    def setUp(self):
        user_state.clear()
        self.actor = f"owner:{self.owner_id}"
        self.client = TestClient(web.app)
        self.csrf = issue_csrf()
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.owner_id, "owner", 600))
        self.client.cookies.set(CSRF_COOKIE, self.csrf)
        catalog.ensure_settings("catalog_a")
        with session_scope() as db:
            row = db.get(CatalogSettings, self.tenant_id)
            row.lease_until = row.lease_token = row.next_generation_at = None
            a = db.get(Tenant, self.tenant_id)
            set_feature(db, a, "property_pdf", True, self.admin_id)
        self.source = {"source_id": "fixture", "source_version": "1", "site_base": "https://www.melketabriz.com"}
        self.source_patch = patch.object(catalog.selection.link_cache, "_source", return_value=self.source)
        self.source_patch.start(); self.addCleanup(self.source_patch.stop)
        self.addCleanup(self.client.close)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        TEMP.cleanup()

    def post(self, suffix, **values):
        return self.client.post(f"/api/tenants/catalog_a/catalogs/{suffix}",
                                json={"csrf_token": self.csrf, **values})

    def draft(self, properties=None, **kwargs):
        return catalog.create_draft("catalog_a", self.actor, selection(properties, **kwargs))

    def options(self, **kwargs):
        return CatalogOptions(advisor_name="مهندس احمدی", business_name="مشاور ۲۴", show_images=False, **kwargs)

    def reset_limit(self):
        with session_scope() as db:
            db.get(CatalogSettings, self.tenant_id).next_generation_at = None

    def test_01_real_pdf_a4_landscape_rtl_cards_watermark_without_property_links(self):
        draft = self.draft([prop(str(i)) for i in range(7)])
        row = catalog.generate("catalog_a", draft, [str(i) for i in range(7)], self.actor,
                options=self.options(cards_per_page=4, watermark_enabled=True, watermark_text="اختصاصی مشاور"))
        pdf = PdfReader(catalog.file_path(row.id))
        self.assertEqual(len(pdf.pages), 2)
        self.assertAlmostEqual(float(pdf.pages[0].mediabox.width), 841.8898, places=2)
        self.assertAlmostEqual(float(pdf.pages[0].mediabox.height), 595.2756, places=2)
        self.assertFalse(pdf.pages[0].get("/Annots"))
        stream = pdf.pages[0].get_contents().get_data()
        self.assertIn(b".06", stream + str(pdf.pages[0]).encode())
        self.assertNotEqual(shaped("مشاور ۲۴"), "مشاور ۲۴")
        fonts = pdf.pages[0]["/Resources"]["/Font"].get_object()
        self.assertTrue(any("Vazirmatn" in str(font.get_object()) for font in fonts.values()))

    def test_v2_portrait_and_landscape_a4_notes_capacity_and_no_card_urls(self):
        import pypdfium2 as pdfium
        for orientation, cards, expected_size in (
            ("landscape", 2, (841.8898, 595.2756)),
            ("landscape", 4, (841.8898, 595.2756)),
            ("landscape", 6, (841.8898, 595.2756)),
            ("portrait", 2, (595.2756, 841.8898)),
            ("portrait", 4, (595.2756, 841.8898)),
        ):
            path = DATA / f"v2-{orientation}-{cards}.pdf"
            payload = {"properties": [asdict(prop(str(index), area=None, rooms=None, floor=None,
                       price=None, building_age=None, construction_year=None, parking=None,
                       elevator=None, amenities=None, description=None)) for index in range(1, cards + 1)],
                       "settings": self.options(orientation=orientation, cards_per_page=cards,
                       watermark_enabled=True, watermark_opacity=.06, notes_lines=3).model_dump(),
                       "cache_key":"fixture", "bot_username":"@advisor_fixture"}
            render(payload, str(path))
            pdf = PdfReader(path)
            self.assertEqual(len(pdf.pages), 1)
            self.assertAlmostEqual(float(pdf.pages[0].mediabox.width), expected_size[0], places=2)
            self.assertAlmostEqual(float(pdf.pages[0].mediabox.height), expected_size[1], places=2)
            self.assertFalse(pdf.pages[0].get("/Annots"), "property card URL annotations must not exist")
            self.assertNotIn(b"https://www.melketabriz.com", pdf.pages[0].get_contents().get_data())
            self.assertNotIn("ثبت نشده", pdf.pages[0].extract_text() or "")
            with pdfium.PdfDocument(str(path)) as document:
                bitmap = document[0].render(scale=.7)
                self.assertGreater(bitmap.width, 300); self.assertGreater(bitmap.height, 400)

    def test_v2_orientation_note_settings_and_limits(self):
        self.assertEqual(CatalogOptions().orientation, "landscape")
        self.assertEqual(CatalogOptions().notes_lines, 3)
        self.assertTrue(CatalogOptions(orientation="portrait", cards_per_page=4))
        with self.assertRaises(ValueError):
            CatalogOptions(orientation="portrait", cards_per_page=6)
        self.assertGreaterEqual(catalog.MAX_PROPERTIES, 500)
        self.assertGreaterEqual(catalog.MAX_PAGES, 100)
        js = (ROOT / "apps/web/static/js/property-catalog.js").read_text(encoding="utf-8")
        css = (ROOT / "apps/web/static/css/property-catalog.css").read_text(encoding="utf-8")
        html = (ROOT / "apps/web/templates/property_catalog.html").read_text(encoding="utf-8")
        self.assertIn("deed_types", js); self.assertIn("orientation", js); self.assertIn("notes_lines", js)
        self.assertIn("catalog-filter-grid", css); self.assertIn("repeat(4,minmax(0,1fr))", css)
        self.assertIn("catalog-settings-panel", html); self.assertIn("catalog-preview", html)

    def test_v3_persian_grouping_preserves_identifiers_and_density_changes_content(self):
        from core import catalog_render
        self.assertEqual(catalog_number(1_000_000), "۱٬۰۰۰٬۰۰۰")
        self.assertEqual(catalog_number(43_680_000_000), "۴۳٬۶۸۰٬۰۰۰٬۰۰۰")
        self.assertEqual(catalog_number(250_000_000), "۲۵۰٬۰۰۰٬۰۰۰")
        self.assertEqual(catalog_number(1200), "۱٬۲۰۰")
        fixture = asdict(prop("48003", price=43_680_000_000, price_per_square_meter=250_000_000,
                              area=1200, description="توضیح واقعی نمونه", amenities="پارکینگ و آسانسور"))
        captures = {}
        original = catalog_render.shaped
        for density in ("summary", "standard", "full"):
            values = []
            def capture(value):
                values.append(str(value))
                return original(value)
            options = self.options(orientation="portrait", columns=2, rows=2, content_density=density)
            with patch.object(catalog_render, "shaped", side_effect=capture):
                render({"properties":[fixture], "settings":options.model_dump(), "cache_key":"fixture"},
                       str(DATA / f"v3-{density}.pdf"))
            captures[density] = "\n".join(values)
        self.assertIn("۴۳٬۶۸۰٬۰۰۰٬۰۰۰ تومان", captures["summary"])
        self.assertIn("۱٬۲۰۰ متر", captures["summary"])
        self.assertIn("کد 48003", captures["summary"])
        self.assertNotIn("۴۸٬۰۰۳", captures["summary"])
        self.assertNotIn("هر متر:", captures["summary"])
        self.assertIn("۲۵۰٬۰۰۰٬۰۰۰ تومان", captures["standard"])
        self.assertIn("امکانات:", captures["standard"])
        self.assertLess(len(captures["summary"]), len(captures["full"]))

    def test_v3_grid_legacy_settings_validation_and_real_nine_card_pages(self):
        import pypdfium2 as pdfium
        legacy = CatalogOptions.model_validate({"orientation":"portrait", "cards_per_page":2})
        self.assertEqual((legacy.columns, legacy.rows, legacy.cards_per_page), (1, 2, 2))
        for orientation, columns, rows, density in (
            ("landscape",2,2,"standard"),("landscape",3,2,"standard"),
            ("landscape",3,3,"summary"),("portrait",3,3,"summary"),
        ):
            options=self.options(orientation=orientation,columns=columns,rows=rows,content_density=density)
            grid=catalog_grid(orientation,columns,rows,density,options.notes_lines)
            self.assertGreaterEqual(grid.card_width,170)
            self.assertGreaterEqual(grid.font_size,8)
            output=DATA / f"grid-{orientation}-{columns}x{rows}.pdf"
            render({"properties":[asdict(prop(str(48003+i),description="نمونهٔ کوتاه"))
                                  for i in range(columns*rows+1)],
                    "settings":options.model_dump(),"cache_key":"fixture"},str(output))
            pdf=PdfReader(output)
            self.assertEqual(len(pdf.pages),2)
            self.assertFalse(pdf.pages[0].get("/Annots"))
            with pdfium.PdfDocument(str(output)) as document:
                image=document[0].render(scale=1).to_pil()
                self.assertGreater(len(image.convert("RGB").getcolors(image.width*image.height)),50)
        standard_nine=self.options(orientation="landscape",columns=3,rows=3,content_density="standard")
        self.assertEqual(standard_nine.cards_per_page,9)
        self.assertGreaterEqual(catalog_grid("landscape",3,3,"standard",3).min_font_size,6.5)
        for values in ({"orientation":"portrait","columns":4,"rows":3,"content_density":"summary"},):
            with self.assertRaises(ValueError):
                CatalogOptions(**values)
        dense=self.options(orientation="landscape",columns=3,rows=3,content_density="summary")
        self.assertEqual(render({"properties":[asdict(prop("48003",title="آپارتمان بزرگ و مجهز در ولیعصر "*8))],
                    "settings":dense.model_dump(),"cache_key":"fixture"},
                   str(DATA / "adaptive-long-title.pdf")), 1)

    def test_v4_nested_api_data_is_normalized_in_real_extracted_pdf(self):
        raw = {
            "code": "60068", "title": "فروش آپارتمان مسکونی ۷۱ متری",
            "city": {"_id": "city_1", "name": "تبریز"},
            "area": {"_id": "6b00d77c3f63633346d66d75", "name": "بارنج"},
            "totalPrice": 10_000_000_000,
            "description": "واحد خوش‌نقشه با دسترسی مناسب.",
            "inputs": {"space": "۷۱", "rooms": "۲", "floor": "طبقه",
                       "amenities": [{"_id": "amenity_1", "name": "پارکینگ"}]},
            "images": [],
        }
        summary = {"code": "60068", "title": raw["title"],
                   "inputs": {"space": "۷۱", "rooms": "۲", "floor": "طبقه"}}
        detail = {"code": "60068", "title": raw["title"], "city": raw["city"],
                  "area": raw["area"], "space": "71", "rooms": "2", "floor": "طبقه",
                  "price": raw["totalPrice"], "is_rental": False,
                  "full_link": "https://example.test/p/60068", "raw": raw, "images": []}
        with patch("bot.api_client.fetch_property_by_code", return_value=detail) as detail_api, \
             patch("bot.share_api.fetch_share_template", return_value=None):
            enriched = property_selection._resolve_property_details(
                [summary], self.source, bot_id="catalog_a", environment="test", concurrency=1)
        detail_api.assert_called_once_with("60068", source={**self.source,
                                  "__cache_bot_id":"catalog_a", "__cache_environment":"test"})
        selected = property_selection._property(enriched[0], self.source)
        self.assertEqual(selected.area_name, "بارنج")
        self.assertIsNone(selected.floor)
        self.assertEqual(selected.amenities, "پارکینگ")
        options = self.options(columns=3, rows=3, content_density="standard", notes_lines=2,
                               font_size_mode="medium", watermark_enabled=True,
                               watermark_text="نمونهٔ امن")
        properties = [asdict(selected)] + [asdict(prop(str(61000 + i), description="شرح کوتاه")) for i in range(8)]
        output = DATA / "v4-60068-landscape-3x3.pdf"
        render({"properties": properties, "settings": options.model_dump(), "cache_key": "fixture"}, str(output))
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(str(output)) as document:
            searchable_text = document[0].get_textpage().get_text_range().replace("\u200e", "")
        self.assertIn("بارنج", searchable_text)
        self.assertIn("۱۰٬۰۰۰٬۰۰۰٬۰۰۰ تومان", searchable_text)
        self.assertIn("60068", searchable_text)
        self.assertNotIn("6b00d77c3f63633346d66d75", searchable_text)
        self.assertNotIn("amenity_1", searchable_text)
        self.assertNotRegex(searchable_text, r"['\"](?:_?id|name|title)['\"]\s*:")
        self.assertNotRegex(searchable_text, r"طبقه\s*(?:\||$)")
        self.assertNotIn("ثبت نشده", searchable_text)

    def test_v4_flexible_portrait_standard_nine_card_and_manual_font_settings(self):
        import pypdfium2 as pdfium
        for orientation in ("landscape", "portrait"):
            options = self.options(orientation=orientation, columns=3, rows=3,
                                   content_density="standard", notes_lines=2,
                                   font_size_mode="small", image_proportion=20)
            path = DATA / f"v4-standard-3x3-{orientation}.pdf"
            render({"properties":[asdict(prop(str(62000+i), description="شرح کوتاه")) for i in range(9)],
                    "settings":options.model_dump(),"cache_key":"fixture"},str(path))
            pdf = PdfReader(path)
            self.assertEqual(len(pdf.pages), 1)
            with pdfium.PdfDocument(str(path)) as document:
                extracted = document[0].get_textpage().get_text_range()
            for index in range(9):
                self.assertIn(str(62000 + index), extracted)
            with pdfium.PdfDocument(str(path)) as document:
                image = document[0].render(scale=.8).to_pil()
                self.assertGreater(image.width, 350)
                self.assertGreater(image.height, 250)
        self.assertEqual(self.options(columns=3, rows=3, font_size_mode="large",
                                      font_size_override=7.2).font_size_override, 7.2)
        override = self.options(columns=2, rows=2, font_size_override=7.2)
        override_pdf = DATA / "v4-font-override.pdf"
        render({"properties":[asdict(prop("63001",description="شرح کوتاه"))],
                "settings":override.model_dump(),"cache_key":"fixture"},str(override_pdf))
        self.assertIn(b"7.4 Tf", PdfReader(override_pdf).pages[0].get_contents().get_data())
        with self.assertRaises(ValueError):
            self.options(font_size_override=12.1)

    def test_v3_saved_grid_preview_and_download_use_same_pdf(self):
        options=self.options(orientation="portrait",columns=3,rows=3,content_density="summary")
        self.assertEqual(self.post("settings",settings=options.model_dump()).status_code,200)
        saved=self.client.get("/api/tenants/catalog_a/catalogs/settings").json()["settings"]
        self.assertEqual((saved["columns"],saved["rows"],saved["cards_per_page"]),(3,3,9))
        draft=self.draft([prop(str(48003+i),description="نمونهٔ کوتاه") for i in range(9)])
        result=self.post("generate",draft_id=draft,codes=[str(48003+i) for i in range(9)],settings=saved)
        self.assertEqual(result.status_code,200,result.text)
        data=result.json()
        preview=self.client.get(data["preview"])
        download=self.client.get(data["download"])
        self.assertEqual(preview.content,download.content)
        self.assertEqual(len(PdfReader(io.BytesIO(preview.content)).pages),1)
        self.assertAlmostEqual(float(PdfReader(io.BytesIO(preview.content)).pages[0].mediabox.width),595.2756,places=2)

    def test_v3_selected_bot_workspace_is_really_visible(self):
        response=self.client.get("/panel/catalogs?bot_id=catalog_a")
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn('id="catalog-app" data-bot="catalog_a"',response.text)
        self.assertIn('class="catalog-workspace" id="catalog-workspace" >',response.text)
        self.assertIn('id="catalog-status" class="notice info"',response.text)
        self.assertIn('data-number="1"',response.text)

    def test_catalog_price_filters_reuse_live_money_formatter_and_submit_raw_values(self):
        shared=(ROOT / "apps/web/static/js/app.js").read_text(encoding="utf-8")
        catalog_js=(ROOT / "apps/web/static/js/property-catalog.js").read_text(encoding="utf-8")
        self.assertIn("window.Advisor24NumberFormat = Object.freeze({formatMoney, parseNumericInput})",shared)
        self.assertIn("const sharedNumberFormat = window.Advisor24NumberFormat",catalog_js)
        self.assertIn("field.addEventListener('input', formatInput)",catalog_js)
        self.assertIn("parseNumber(field.value)",catalog_js)
        self.assertIn("else if(field.value!=='')",catalog_js)
        self.assertIn("Number.isSafeInteger(value)",catalog_js)

    def test_v2_filter_selection_resolves_real_exact_code_detail_without_fake_defaults(self):
        summary = {"code":"48003", "title":"آپارتمان ولیعصر", "inputs":{}}
        detail_raw = {"code":"48003", "description":"نورگیر و خوش‌نقشه",
                      "inputs":{"space":"۱۵۶", "rooms":"۳", "floor":"۲", "year":"۱۴۰۲",
                                "parking":False, "elevator":True, "docType":"شش دانگ",
                                "amenities":["انباری","بالکن"]}}
        detailed = {"code":"48003", "title":"آپارتمان ولیعصر", "city":"تبریز", "area":"ولیعصر",
                    "space":"156", "rooms":"3", "floor":"2", "year":"1402", "price":28000000000,
                    "price_per_meter":180000000, "amenities":"انباری، بالکن", "doc_type":"شش دانگ",
                    "is_rental":False, "full_link":"https://example.test/p/48003", "raw":detail_raw,
                    "images":[]}
        with patch("bot.api_client.fetch_property_by_code", return_value=detailed) as code_detail, \
             patch("bot.share_api.fetch_share_template", side_effect=AssertionError("complete code detail should be enough")):
            rows = property_selection._resolve_property_details([summary], self.source,
                       bot_id="catalog_a", environment="test", concurrency=2)
        code_detail.assert_called_once()
        selected = property_selection._property(rows[0], self.source)
        self.assertEqual((selected.area, selected.rooms, selected.floor), ("156", "3", "2"))
        self.assertEqual(selected.construction_year, "1402")
        self.assertIs(selected.parking, False); self.assertIs(selected.elevator, True)
        self.assertEqual(selected.doc_type, "شش دانگ")
        self.assertEqual(selected.price, 28000000000)
        self.assertNotEqual(selected.area, 1)
        self.assertIsNone(property_selection._property({"code":"48004","inputs":{}}, self.source).area)
        self.assertIsNone(property_selection._property({"code":"48005","space":1,"inputs":{"space":"1"}}, self.source).area)
        choices = web._search_link_options({"areas": []})["deed_types"]
        self.assertEqual(choices, [{"value":"sixdong","label":"شش‌دانگ"}])

    def test_v2_catalog_filter_path_uses_detail_adapter_and_preserves_selected_source_values(self):
        summary = {"code":"58001", "title":"واحد نمونه", "inputs":{"space":"1"}, "space":"1"}
        full_raw = {"code":"58001", "description":"شرح واقعی", "inputs":{
            "space":"۱۲۵", "rooms":"۲", "floor":"۳", "year":"۱۳۹۹",
            "parking":"ندارد", "elevator":"دارد", "docType":"شش دانگ",
            "amenities":["انباری"]}}
        detail = {"code":"58001", "title":"واحد نمونه", "city":"تبریز", "area":"ولیعصر",
                  "space":"125", "rooms":"2", "floor":"3", "year":"1399", "price":12000000000,
                  "is_rental":False, "full_link":"https://example.test/p/58001", "raw":full_raw,
                  "images":[]}
        with patch.object(property_selection.link_cache,"_source",return_value=self.source), \
             patch("bot.api_client.fetch_properties",return_value={"status":True,"list":[summary]}) as listing, \
             patch("bot.api_client.fetch_property_by_code",return_value=detail) as detail_call:
            result=property_selection.select_filters("catalog_a",{"mode":"filters","deed_types":["sixdong"]},
                         page_size=1,include_details=True)
        listing.assert_called_once(); detail_call.assert_called_once()
        property_row=result.properties[0]
        self.assertEqual(property_row.area,"125")
        self.assertEqual(property_row.rooms,"2")
        self.assertEqual(property_row.floor,"3")
        self.assertIs(property_row.parking,False); self.assertIs(property_row.elevator,True)
        self.assertEqual(property_row.doc_type,"شش دانگ")

    def test_v2_share_template_fallback_extracts_markdown_variants_and_explicit_no(self):
        summary={"code":"58002","title":"آگهی نمونه","inputs":{}}
        partial={"code":"58002","title":"آگهی نمونه","is_rental":False,
                 "full_link":"https://example.test/p/58002","space":None,"rooms":"","floor":"",
                 "year":"","amenities":"","raw":{"code":"58002","inputs":{}},"images":[]}
        template=("متراژ: **۱۲۵**\nتعداد اتاق: **۲**\nطبقه: **۳**\nسال ساخت: **۱۳۹۹**\n"
                  "نوع سند: **شش دانگ**\n🔸 **پارکینگ:** **ندارد** | **آسانسور:** **دارد**\n"
                  "محله: **ولیعصر**\nتوضیحات: **نورگیر و خوش‌نقشه**")
        with patch("bot.api_client.fetch_property_by_code",return_value=partial), \
             patch("bot.share_api.fetch_share_template",return_value=template) as share:
            rows=property_selection._resolve_property_details([summary],self.source,
                       bot_id="catalog_a",environment="test",concurrency=1)
        share.assert_called_once()
        property_row=property_selection._property(rows[0],self.source)
        self.assertEqual(property_row.area,"۱۲۵")
        self.assertEqual(property_row.rooms,"۲")
        self.assertEqual(property_row.floor,"۳")
        self.assertEqual(property_row.construction_year,"۱۳۹۹")
        self.assertEqual(property_row.area_name,"ولیعصر")
        self.assertIs(property_row.parking,False); self.assertIs(property_row.elevator,True)
        self.assertEqual(property_row.description,"نورگیر و خوش‌نقشه")
        self.assertEqual(property_row.doc_type,"شش دانگ")

    def test_02_layouts_long_content_missing_price_and_images(self):
        for cards in (2, 4, 6):
            path = DATA / f"layout-{cards}.pdf"
            payload = {"properties": [asdict(prop(str(i), price=None, description="متن بلند فارسی " * 1000)) for i in range(13)],
                       "settings": self.options(cards_per_page=cards).model_dump(), "cache_key": "fixture"}
            render(payload, str(path))
            self.assertEqual(len(PdfReader(path).pages), (13 + cards - 1) // cards)
            self.assertLess(path.stat().st_size, 1_000_000)

    def test_03_settings_logo_and_branding_are_tenant_specific(self):
        options = self.options(title="کاتالوگ اختصاصی احمدی", watermark_enabled=True)
        self.assertEqual(self.post("settings", settings=options.model_dump()).status_code, 200)
        self.assertEqual(catalog.get_settings("catalog_a")["settings"]["title"], options.title)
        self.assertNotEqual(catalog.get_settings("catalog_b")["settings"]["title"], options.title)
        image = io.BytesIO(); Image.new("RGB", (60,60), "green").save(image, "PNG")
        response = self.client.post("/api/tenants/catalog_a/catalogs/logo",
                      data={"csrf_token": self.csrf}, files={"logo": ("brand.png", image.getvalue(), "image/png")})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(catalog.get_settings("catalog_a")["has_logo"])
        self.assertFalse(catalog.get_settings("catalog_b")["has_logo"])
        with session_scope() as db:
            self.assertGreater(len(db.scalars(select(AdminAudit).where(AdminAudit.target == "catalog_a")).all()), 0)

    def test_04_authorization_csrf_and_feature_cannot_be_bypassed(self):
        self.assertEqual(self.client.get("/api/tenants/catalog_b/catalogs/settings").status_code, 403)
        self.assertEqual(self.client.post("/api/tenants/catalog_a/catalogs/settings", json={"settings": {}}).status_code, 403)
        saved = catalog.get_settings("catalog_a")
        with session_scope() as db:
            set_feature(db, db.get(Tenant, self.tenant_id), "property_pdf", False, self.admin_id)
        self.assertEqual(self.post("generate", draft_id="0"*32, codes=["48003"]).status_code, 403)
        self.assertEqual(self.client.get("/api/tenants/catalog_a/catalogs/settings").status_code, 403)
        self.assertEqual(saved, catalog.get_settings("catalog_a"))

    def test_catalog_bot_inventory_matches_management_and_recognizes_test_bot(self):
        with session_scope() as db:
            existing = db.scalar(select(Tenant).where(Tenant.bot_id == "test_bot"))
            if existing is None:
                existing = Tenant(bot_id="test_bot", display_name="بات تست", bot_type="advisor",
                                  environment="test", status="connection_verified",
                                  config_json=json.dumps({"advisor_name": "عمو پویا", "connection_status": "verified",
                                                          "runtime_status": "running"}))
                db.add(existing); db.flush()
                db.add(BaleBotIdentity(tenant_id=existing.id, bale_bot_id="1879821499", username="amoopouya1bot"))
            else:
                existing.display_name = "بات تست"
                existing.environment = "test"
                existing.config_json = json.dumps({"advisor_name": "عمو پویا", "connection_status": "verified",
                                                   "runtime_status": "running"})
                identity = db.scalar(select(BaleBotIdentity).where(BaleBotIdentity.tenant_id == existing.id))
                if identity is None:
                    db.add(BaleBotIdentity(tenant_id=existing.id, bale_bot_id="1879821499", username="amoopouya1bot"))
                else:
                    identity.bale_bot_id, identity.username = "1879821499", "amoopouya1bot"
            # No owner and no override: the bot must still be listed as disabled by default.
            existing.owner_id = None
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.admin_id, "superadmin", 600))
        management = self.client.get("/admin/bots", params={"environment": "test", "q": "1879821499"})
        page = self.client.get("/panel/catalogs", params={"environment": "test", "q": "1879821499"})
        self.assertEqual(management.status_code, 200)
        self.assertEqual(page.status_code, 200, page.text[:400])
        self.assertIn("دستیار هوشمند عمو پویا", management.text)
        self.assertIn("دستیار هوشمند عمو پویا", page.text)
        self.assertIn("@amoopouya1bot", page.text)
        self.assertIn("1879821499", page.text)
        self.assertIn('data-bot-id="test_bot"', page.text)
        self.assertIn("PDF غیرفعال", page.text)
        self.assertIn("قابلیت PDF توسط Superadmin غیرفعال است", page.text)
        self.assertIn('data-bot=""', page.text)
        # The superadmin inventory does not depend on Owner mapping or an override.
        with session_scope() as db:
            tenant = db.scalar(select(Tenant).where(Tenant.bot_id == "test_bot"))
            self.assertIsNone(tenant.owner_id)
            self.assertFalse(web.feature_states(db, tenant)["property_pdf"])

    def test_catalog_owner_scope_and_superadmin_environment_search_pagination(self):
        with session_scope() as db:
            for index in range(23):
                tenant = Tenant(bot_id=f"catalog-page-{index:02}", display_name=f"کاتالوگ {index:02}",
                                bot_type="advisor", environment="test", status="active")
                db.add(tenant); db.flush()
                db.add(BaleBotIdentity(tenant_id=tenant.id, bale_bot_id=f"9900{index:02}", username=f"catalog{index:02}"))
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.admin_id, "superadmin", 600))
        page_two = self.client.get("/panel/catalogs", params={"environment": "test", "q": "catalog-page-", "page": 2, "page_size": 5})
        self.assertEqual(page_two.status_code, 200)
        self.assertEqual(page_two.text.count('class="panel catalog-bot-card"'), 5)
        self.assertIn("catalog-page-05", page_two.text)
        self.assertIn("page=3", page_two.text)
        by_bale_id = self.client.get("/panel/catalogs", params={"environment": "test", "q": "990022"})
        self.assertIn('data-bot-id="catalog-page-22"', by_bale_id.text)
        self.assertNotIn('data-bot-id="catalog-page-21"', by_bale_id.text)

        self.client.cookies.set(SESSION_COOKIE, issue_session(self.owner_id, "owner", 600))
        owner_page = self.client.get("/panel/catalogs")
        self.assertEqual(owner_page.status_code, 200)
        self.assertIn('data-bot-id="catalog_a"', owner_page.text)
        self.assertNotIn('data-bot-id="catalog_b"', owner_page.text)
        self.assertNotIn('data-bot-id="test_bot"', owner_page.text)

    def test_catalog_config_stays_tenant_bound_when_switching_bot(self):
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.owner_id, "owner", 600))
        first = self.options(title="تنظیم بات الف")
        self.assertEqual(self.post("settings", settings=first.model_dump()).status_code, 200)
        # The other Owner and Superadmin can reach only their authorized tenant context.
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.other_id, "owner", 600))
        other_page = self.client.get("/panel/catalogs?bot_id=catalog_b")
        self.assertEqual(other_page.status_code, 200)
        self.assertIn('data-bot="catalog_b"', other_page.text)
        self.assertEqual(catalog.get_settings("catalog_b")["settings"]["title"], CatalogOptions().title)
        self.assertEqual(catalog.get_settings("catalog_a")["settings"]["title"], "تنظیم بات الف")

    def test_05_review_order_removal_generate_preview_and_download(self):
        page = self.client.get("/panel/catalogs?bot_id=catalog_a")
        self.assertEqual(page.status_code, 200)
        self.assertIn("کاتالوگ‌ساز آگهی‌ها", page.text)
        draft = self.draft([prop("48003"), prop("58629"), prop("58630")])
        response = self.post("generate", draft_id=draft, codes=["58630", "48003"], settings=self.options().model_dump())
        self.assertEqual(response.status_code, 200, response.text)
        value = response.json()
        preview = self.client.get(value["preview"])
        download = self.client.get(value["download"])
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.content, download.content)
        self.assertIn("inline", preview.headers["content-disposition"])
        self.assertIn("attachment", download.headers["content-disposition"])
        self.assertEqual(preview.headers["x-frame-options"], "SAMEORIGIN")
        self.assertIn("no-store", preview.headers["cache-control"])
        row = catalog.get_catalog("catalog_a", value["id"])
        self.assertEqual([p["code"] for p in json.loads(row.selection_json)["properties"]], ["58630", "48003"])
        self.client.cookies.set(SESSION_COOKIE, issue_session(self.other_id, "owner", 600))
        self.assertEqual(self.client.get(value["preview"]).status_code, 403)

    def test_06_invalid_and_missing_codes_need_explicit_acknowledgement(self):
        draft = self.draft(missing=["99999"], invalid=["bad"])
        with self.assertRaises(catalog.CatalogError):
            catalog.generate("catalog_a", draft, ["48003"], self.actor, options=self.options())
        row = catalog.generate("catalog_a", draft, ["48003"], self.actor,
                               options=self.options(), acknowledge_missing=True)
        self.assertTrue(catalog.file_path(row.id).exists())
        self.assertEqual(json.loads(row.selection_json)["missing_codes"], ["99999"])

    def test_07_injected_property_or_foreign_draft_rejected(self):
        draft = self.draft()
        for codes in (["another"], ["48003", "48003"], []):
            with self.assertRaises(catalog.CatalogError):
                catalog.generate("catalog_a", draft, codes, self.actor, options=self.options())
        with self.assertRaises(catalog.CatalogError):
            catalog.get_catalog("catalog_b", draft)
        with self.assertRaises(catalog.CatalogError):
            catalog.generate("catalog_a", draft, ["48003"], "bale:33", options=self.options())

    def test_08_source_failure_is_not_empty_success(self):
        draft = self.draft(errors=[{"code": "48003", "reason": "source_unavailable"}])
        with self.assertRaises(catalog.CatalogError):
            catalog.generate("catalog_a", draft, ["48003"], self.actor, options=self.options())

    def test_09_bounded_limits_lease_crash_recovery_and_timeout(self):
        with self.assertRaises(catalog.CatalogError):
            catalog.select_properties("catalog_a", "bale:12", codes=[str(i) for i in range(40)])
        token = catalog.acquire("catalog_a", self.actor)
        with self.assertRaises(catalog.CatalogError):
            catalog.acquire("catalog_a", self.actor)
        with session_scope() as db:
            db.get(CatalogSettings, self.tenant_id).lease_until = catalog.now() - timedelta(seconds=1)
        recovered = catalog.acquire("catalog_a", self.actor)
        self.assertNotEqual(token, recovered)
        catalog.release("catalog_a", recovered)
        draft = self.draft()
        import subprocess
        with patch.object(catalog.subprocess, "run", side_effect=subprocess.TimeoutExpired("renderer", 1)):
            with self.assertRaises(catalog.CatalogError):
                catalog.generate("catalog_a", draft, ["48003"], self.actor, options=self.options())
        with session_scope() as db:
            self.assertIsNone(db.get(CatalogSettings, self.tenant_id).lease_token)

    def test_10_migration_repeatable_postgresql_ddl_and_existing_rows(self):
        from scripts.migrate_property_catalogs import main
        with session_scope() as db:
            before = [(t.bot_id,t.owner_id,t.config_json) for t in db.scalars(select(Tenant)).all()]
        main(); main()
        for model in (CatalogSettings, PropertyCatalog):
            ddl = str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))
            self.assertIn("CREATE TABLE", ddl)
            self.assertIn("REFERENCES tenants", ddl)
        with session_scope() as db:
            self.assertEqual(before, [(t.bot_id,t.owner_id,t.config_json) for t in db.scalars(select(Tenant)).all()])

    def test_11_safe_raster_and_ssrf_rejection(self):
        for raw in ("http://127.0.0.1/x", "file:///etc/passwd", "https://evil.invalid/x", "https://user:secret@www.melketabriz.com/x"):
            with self.assertRaises(ValueError):
                approved_image_url(raw, self.source)
        with patch("core.catalog_media.socket.getaddrinfo", return_value=[(2,1,6,"",("127.0.0.1",443))]):
            with self.assertRaises(ValueError):
                approved_image_url("https://www.melketabriz.com/x", self.source)
        with self.assertRaises(Exception):
            raster_bytes(b'<svg onload="alert(1)"></svg>')
        with self.assertRaises(ValueError):
            raster_bytes(b"x" * (5 * 1024**2 + 1))
        image=io.BytesIO();Image.new("RGB",(300,200),"green").save(image,"PNG")
        self.assertTrue(raster_bytes(image.getvalue()).startswith(b"\xff\xd8"))

    def test_12_customer_bale_delivery_exact_document_and_disabled_callback(self):
        state = get_state(90); state.user_id = "90"
        draft = catalog.create_draft("catalog_a", "bale:90", selection())
        state.catalog_step="confirm";state.catalog_draft_id=draft;state.catalog_codes=["48003"]
        delivered = []
        async def capture_document(*args, **kwargs):
            delivered.append(kwargs["document"].read())
        client = SimpleNamespace(send_document=AsyncMock(side_effect=capture_document), send_message=AsyncMock(), answer_callback_query=AsyncMock())
        send.set_client(client)
        try:
            # Existing worker invokes the flow; no new poller and no live messages.
            options=self.options()
            actual = catalog.generate
            with patch.object(flow.service, "generate", side_effect=lambda *a,**k: actual(*a,options=options,**k)):
                asyncio.run(flow.handle_callback(90,state,"generate"))
            client.send_document.assert_awaited_once()
            kwargs=client.send_document.await_args.kwargs
            self.assertEqual(kwargs["filename"],"advisor24-catalog.pdf")
            self.assertTrue(delivered[0].startswith(b"%PDF-"))
            self.assertEqual(len(PdfReader(io.BytesIO(delivered[0])).pages),1)
            self.assertEqual(state.catalog_step,"idle")
            with session_scope() as db:
                set_feature(db,db.get(Tenant,self.tenant_id),"property_pdf",False,self.admin_id)
            call=SimpleNamespace(data="catalog_generate",id="test",from_user=SimpleNamespace(id=90))
            asyncio.run(callbacks.handle_callback(call))
            self.assertIn("غیرفعال",client.answer_callback_query.await_args.kwargs["text"])
            self.assertEqual(client.send_document.await_count,1)
        finally:
            send.set_client(None)

    def test_13_selection_endpoint_reuses_engine_and_filter_validator(self):
        with patch.object(catalog,"_run_selection",return_value=selection()) as lookup:
            response=self.post("select",codes="48003")
            self.assertEqual(response.status_code,200,response.text)
            lookup.assert_called_once()
        from core.catalog_select import select_page
        with patch.object(catalog.selection,"select_codes",return_value="fixture") as engine_lookup:
            self.assertEqual(select_page({"bot_id":"catalog_a","codes":["48003"],"page":1,"page_size":24}),"fixture")
            engine_lookup.assert_called_once_with("catalog_a",["48003"],batch_size=4,concurrency=2,
                                                  include_details=True,page=1,page_size=24)
        # Existing filter validator rejects unsupported trade before any fetch.
        response=self.post("select",filters={"trade":"invalid"})
        self.assertEqual(response.status_code,422)

    def test_14_actual_pdf_raster_preview_is_nonempty_and_glyphs_present(self):
        import pypdfium2 as pdfium
        output=DATA/"visual.pdf"
        payload={"properties":[asdict(prop(str(i))) for i in range(4)],
                 "settings":self.options(watermark_enabled=True,watermark_text="مشاور ۲۴").model_dump(),
                 "cache_key":"fixture","bot_link":"https://ble.ir/advisor_fixture"}
        render(payload,str(output))
        with pdfium.PdfDocument(str(output)) as document:
            page=document[0]
            image=page.render(scale=1.5).to_pil()
            self.assertEqual(image.size,(1263,893))
            colors=image.convert("RGB").getcolors(image.width*image.height)
            self.assertGreater(len(colors),100)
            artifact=Path(os.getenv("CATALOG_TEST_PREVIEW",str(DATA/"preview.png")))
            artifact.parent.mkdir(parents=True,exist_ok=True)
            image.save(artifact)
            print("CATALOG_VISUAL_PREVIEW:",artifact)

    def test_15_image_crop_real_render_and_logo_watermark(self):
        picture=io.BytesIO(); Image.new("RGB",(900,300),"#C6A66B").save(picture,"PNG")
        logo=io.BytesIO(); Image.new("RGBA",(100,100),"#123F35").save(logo,"PNG")
        path=DATA/"image-cards.pdf"
        payload={"properties":[asdict(prop())],"settings":CatalogOptions(
                 watermark_enabled=True,watermark_logo=True).model_dump(),"cache_key":"fixture",
                 "logo":base64.b64encode(logo.getvalue()).decode()}
        with patch("core.catalog_render.primary_image",return_value=picture.getvalue()) as fetched:
            render(payload,str(path))
        fetched.assert_called_once()
        self.assertGreater(len(PdfReader(path).pages[0].images),0)

    def test_16_customer_select_missing_confirmation_and_midflow_disable(self):
        state=UserState(user_id="91")
        client=SimpleNamespace(send_message=AsyncMock(),send_document=AsyncMock())
        send.set_client(client)
        try:
            with patch.object(catalog,"_run_selection",return_value=selection(missing=["99999"])):
                asyncio.run(flow.handle_text(91,state,"48003,99999"))
            self.assertEqual(state.catalog_step,"confirm")
            self.assertEqual(state.catalog_codes,["48003"])
            self.assertIn("99999",client.send_message.await_args.args[1])
            with session_scope() as db:
                set_feature(db,db.get(Tenant,self.tenant_id),"property_pdf",False,self.admin_id)
            asyncio.run(flow.handle_callback(91,state,"generate"))
            self.assertEqual(state.catalog_step,"idle")
            client.send_document.assert_not_awaited()
        finally:
            send.set_client(None)

    def test_17_selection_pagination_merged_on_server_preserves_order(self):
        with patch.object(catalog,"_run_selection",return_value=selection([prop("11111")])):
            first=self.post("select",codes="11111,22222").json()
        with patch.object(catalog,"_run_selection",return_value=selection([prop("22222")])):
            second=self.post("select",codes="11111,22222",page=2,previous_draft=first["draft_id"])
        self.assertEqual(second.status_code,200,second.text)
        self.assertEqual([row["code"] for row in second.json()["selection"]["properties"]],["11111","22222"])

    def test_18_selection_worker_uses_existing_filter_search_and_timeout(self):
        from core.catalog_select import select_page
        with patch.object(catalog.selection,"select_filters",return_value="filters") as selected:
            self.assertEqual(select_page({"bot_id":"catalog_a","filters":{"trade":"خرید"},
                             "codes":None,"page":2,"page_size":24}),"filters")
            selected.assert_called_once_with("catalog_a",{"trade":"خرید"},include_details=True,page=2,page_size=24)
        import subprocess
        with patch.object(catalog.subprocess,"run",side_effect=subprocess.TimeoutExpired("selector",1)):
            with self.assertRaises(catalog.CatalogError):
                catalog._run_selection({"bot_id":"catalog_a","codes":["48003"]})

    def test_19_disabled_pdf_download_and_anonymous_access(self):
        draft=self.draft()
        row=catalog.generate("catalog_a",draft,["48003"],self.actor,options=self.options())
        url=f"/api/tenants/catalog_a/catalogs/{row.id}/pdf"
        with session_scope() as db:
            set_feature(db,db.get(Tenant,self.tenant_id),"property_pdf",False,self.admin_id)
        self.assertEqual(self.client.get(url).status_code,403)
        self.assertTrue(catalog.file_path(row.id).exists())
        self.client.cookies.clear()
        self.assertEqual(self.client.get(url).status_code,401)

    def test_20_invalid_settings_document_page_limit_and_unsafe_paths(self):
        self.assertEqual(self.post("settings",settings={"cards_per_page":5}).status_code,422)
        self.assertEqual(self.post("settings",settings={"primary":"javascript:alert(1)"}).status_code,422)
        with self.assertRaises(catalog.CatalogError):
            catalog.file_path("../secrets")
        draft=self.draft([prop(str(i)) for i in range(5)])
        with patch.object(catalog,"MAX_PAGES",1):
            with self.assertRaises(catalog.CatalogError):
                catalog.generate("catalog_a",draft,[str(i) for i in range(5)],self.actor,
                                 options=self.options(cards_per_page=2))

    def test_21_real_selection_subprocess_reuses_database_cache(self):
        from bot import api_client
        from core.property_sources import default_source_config, source_config_path
        # Guard against ever reading an operational fixture with this name.
        self.assertFalse(source_config_path("catalog_a").exists())
        with patch.dict(os.environ, {"PROPERTY_SOURCE_ID":"catalog-test-source", "PROPERTY_SOURCE_VERSION":"test",
                  "API_BASE_URL":"http://127.0.0.1:9", "SITE_BASE":"https://fixture.example.invalid"}):
            source={**default_source_config(),"__cache_bot_id":"catalog_a","__cache_environment":"production"}
            raw={"code":"90777","title":"آگهی کش‌شده", "space":100,"totalPrice":5000000000,
                 "isPublished":True,"inputs":{"rooms":2}}
            api_client._db_cache_set({"code":"90777"},1,100,{"status":True,"list":[raw]},
                                     source=source,operation="code")
            result=catalog._run_selection({"bot_id":"catalog_a","codes":["90777"],"filters":None,
                                           "saved_link":None,"page":1,"page_size":24})
        self.assertFalse(result["errors"])
        self.assertEqual(result["properties"][0]["code"],"90777")
        self.assertEqual(result["properties"][0]["price_per_square_meter"],50000000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
