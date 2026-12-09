import importlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pydantic import ValidationError

from bot.share_api import fetch_share_template, fetch_share_template_result
from property_mcp_impl import descriptions

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "property_mcp_impl"))
with patch.dict(os.environ, {"PROPERTY_LOOKUP_API_KEY": "test-placeholder-not-a-credential"}):
    mcp_main = importlib.import_module("property_mcp_impl.main")
from property_mcp_impl import published_catalog as catalog


class PublishedCatalogTests(unittest.TestCase):
    def test_source_pagination_preserves_filters(self):
        query = catalog.Query(trade="فروش", ptype="آپارتمان", rooms_min=3)
        with patch.object(catalog, "get_source", return_value={"list": [], "totalPages": 3}) as source:
            first = catalog.search(query, 1, 5)
            nxt = first["next_request"]
            catalog.search(catalog.Query(**nxt["query"]), nxt["page"], nxt["limit"])
        first_params, second_params = [call.args[1] for call in source.call_args_list]
        self.assertEqual({**first_params, "page": 2}, second_params)
        self.assertEqual(first_params["inputs[room_whole][gte]"], 3)
        self.assertEqual(first_params["propertyTypeName"], "آپارتمان")
        self.assertEqual(first["scope"], "published_only")

    def test_reject_unknown_filter_and_unsafe_code(self):
        with self.assertRaises(ValidationError):
            catalog.Query.model_validate({"ignored_filter": 1})
        with self.assertRaises(ValueError):
            catalog.share_details("../list")

    def test_nested_areas_and_no_raw_share_template(self):
        with patch.object(catalog, "get_source", return_value={"list": [
                {"_id": "top", "name": "Top", "lines": [{"_id": "child", "name": "Child"}]}],
                "totalPages": 2}):
            self.assertEqual(catalog.area_options()["items"][0]["subareas"][0]["id"], "child")
        with patch.object(catalog, "get_source", return_value={"template": "contact payload"}):
            self.assertNotIn("contact payload", str(catalog.share_details("61783")))

    def test_share_template_result_reads_the_caption_source_field(self):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "status": "success",
            "data": {"code": "61783", "template": "متن اصلی آگهی"},
        }
        with patch("bot.share_api.requests.get", return_value=response) as request:
            result = fetch_share_template_result("61783", use_cache=False, cache_result=False)

        self.assertEqual(result, {
            "status": "available", "template": "متن اصلی آگهی", "code": "61783",
        })
        self.assertTrue(request.call_args.args[0].endswith("/61783"))
        self.assertEqual(request.call_args.kwargs["timeout"], (3, 8))

    def test_share_template_result_rejects_a_mismatched_response_code(self):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "status": "success",
            "data": {"code": "61784", "template": "متن آگهی دیگر"},
        }
        with patch("bot.share_api.requests.get", return_value=response):
            result = fetch_share_template_result("61783", use_cache=False, cache_result=False)

        self.assertEqual(result["status"], "fetch_error")
        self.assertIsNone(result["template"])

    def test_caption_helper_keeps_its_existing_text_contract(self):
        with patch("bot.share_api.fetch_share_template_result", return_value={
            "status": "available", "template": "متن منبع", "code": "61783",
        }):
            self.assertEqual(fetch_share_template("61783"), "متن منبع")
        with patch("bot.share_api.fetch_share_template_result", return_value={
            "status": "no_description", "template": None, "code": "61783",
        }):
            self.assertIsNone(fetch_share_template("61783"))

    def test_description_fetch_keeps_missing_and_failed_rows_and_redacts_contacts(self):
        raw_template = (
            "متن اصلی آگهی\nقیمت: ۸۵۰۰۰۰۰۰۰۰\nنوع مالکیت: شخصی\n"
            "شماره تماس: 09123456789\n"
            "041-12345678"
        )

        def fetch(code, *args, **kwargs):
            if code == "61783":
                return {"status": "available", "template": raw_template, "code": code}
            if code == "61784":
                return {"status": "no_description", "template": None, "code": code}
            return {"status": "fetch_error", "template": None, "code": code}

        with patch.object(descriptions, "fetch_share_template_result", side_effect=fetch):
            result = descriptions.fetch_descriptions(["61783", "61784", "61785"])

        self.assertEqual(
            result["61783"]["description"],
            "متن اصلی آگهی\nقیمت: ۸۵۰۰۰۰۰۰۰۰\nنوع مالکیت: شخصی",
        )
        self.assertEqual(result["61783"]["description_status"], "available_redacted")
        self.assertNotIn("09123456789", str(result))
        self.assertNotIn("041-12345678", str(result))
        self.assertEqual(result["61784"]["description"], None)
        self.assertEqual(result["61784"]["description_status_label"], "بدون توضیح")
        self.assertEqual(result["61785"]["description"], None)
        self.assertEqual(result["61785"]["description_status_label"], "خطا در دریافت")

    def test_search_attaches_descriptions_to_each_page_without_changing_pagination(self):
        source_data = {
            "list": [{"code": "61783"}, {"code": "61784"}],
            "totalPages": 2,
        }
        description_map = {
            "61783": {
                "description": "متن 61783",
                "description_status": "available",
                "description_status_label": "موجود",
            },
            "61784": {
                "description": None,
                "description_status": "no_description",
                "description_status_label": "بدون توضیح",
            },
        }
        query = catalog.Query(area_ids=["0123456789abcdef01234567"], trade="فروش")
        with (
            patch.object(catalog, "get_source", return_value=source_data) as source,
            patch("bot.api_client.parse_property", side_effect=lambda row: row),
            patch("bot.api_client._is_published_property", return_value=True),
            patch.object(catalog, "fetch_descriptions", return_value=description_map),
        ):
            first = catalog.search(query, page=1, limit=2)
            second = catalog.search(query, page=first["next_request"]["page"], limit=2)

        self.assertEqual([item["code"] for item in first["items"]], ["61783", "61784"])
        self.assertEqual(first["items"][0]["description"], "متن 61783")
        self.assertEqual(first["items"][1]["description_status"], "no_description")
        self.assertEqual(first["next_page"], 2)
        self.assertIsNone(second["next_page"])
        first_params, second_params = [call.args[1] for call in source.call_args_list]
        self.assertEqual(
            {key: value for key, value in first_params.items() if key not in {"page", "limit"}},
            {key: value for key, value in second_params.items() if key not in {"page", "limit"}},
        )
        self.assertEqual(source.call_args_list[1].args[1]["page"], 2)

    def test_description_lookup_error_is_limited_to_its_row(self):
        def fetch(code, *args, **kwargs):
            if code == "61783":
                raise TimeoutError
            return {"status": "available", "template": "متن اصلی", "code": code}

        with patch.object(descriptions, "fetch_share_template_result", side_effect=fetch):
            result = descriptions.fetch_descriptions(["61783", "61784"])

        self.assertEqual(result["61783"]["description"], None)
        self.assertEqual(result["61783"]["description_status"], "fetch_error")
        self.assertEqual(result["61784"]["description"], "متن اصلی")

    def test_single_and_batch_property_results_keep_description_inside_data(self):
        available = {
            "description": "متن 61783",
            "description_status": "available",
            "description_status_label": "موجود",
        }
        missing = {
            "description": None,
            "description_status": "no_description",
            "description_status_label": "بدون توضیح",
        }
        with (
            patch.object(mcp_main, "_call", return_value={"ok": True, "data": {"code": "61783"}}),
            patch.object(mcp_main, "fetch_descriptions", return_value={"61783": available}),
        ):
            single = mcp_main.get_property("61783")
        with (
            patch.object(mcp_main, "_call", return_value={
                "ok": True,
                "results": [
                    {"code": "61783", "status": "found", "data": {"code": "61783"}},
                    {"code": "61784", "status": "found", "data": {"code": "61784"}},
                    {"code": "61785", "status": "not_found", "data": None},
                ],
            }),
            patch.object(mcp_main, "fetch_descriptions", return_value={
                "61783": available, "61784": missing,
            }),
        ):
            batch = mcp_main.get_properties_batch(["61783", "61784", "61785"])

        self.assertEqual(single["data"]["description"], "متن 61783")
        self.assertEqual(batch["results"][0]["data"]["description"], "متن 61783")
        self.assertEqual(batch["results"][1]["data"]["description_status"], "no_description")
        self.assertIsNone(batch["results"][2]["data"])
