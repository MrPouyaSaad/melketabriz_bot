import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from core.property_timestamps import source_timestamps
from property_mcp_impl.channel_posts import deliver_public, prepare_post, public_target
from property_mcp_impl.delivery import Ledger, Rejected
from property_mcp_impl.filing_report import count_report, render_report, scan_catalog
from property_mcp_impl.fresh_selection import filing_handoff, select_recent
from property_mcp_impl.private_filing import deliver_report


class PropertyChannelWorkflows(unittest.TestCase):
    def test_recent_updates_across_source_and_mcp_pages(self):
        from property_mcp_impl.published_catalog import Query, search

        now = datetime(2026, 12, 12, 9, tzinfo=timezone.utc)

        def raw(code, age, **extra):
            return {"_id": str(code), "code": code, "isPublished": True,
                    "currentStatus": {"name": "منتشر شده"},
                    "createdAt": (now - timedelta(days=365)).isoformat(),
                    "updatedAt": (now - timedelta(minutes=age)).isoformat(), **extra}

        boundary = raw(100, 60)
        rows = [boundary, raw(111, 61), raw(112, 0, updatedAt=None),
                raw(113, -1), raw(114, 1, isPublished=False)]
        rows += [raw(1000 + n, 120 + n) for n in range(44)]
        rows += [raw(100, 59, _id="another-record"), raw(115, 58)]
        query = Query(sort="updated_at_desc")

        def get_source(path, params):
            self.assertEqual(path, "/properties/list")
            self.assertEqual(params["sort"], "-updatedAt")
            start = (params["page"] - 1) * params["limit"]
            return {"list": rows[start:start + params["limit"]], "totalPages": 2, "total": len(rows)}

        with patch("property_mcp_impl.published_catalog.get_source", side_effect=get_source) as source, \
                patch("property_mcp_impl.published_catalog.fetch_descriptions", return_value={}):
            first = search(query, page=1, limit=2)
            snapshot = first["snapshot"]
            self.assertEqual(first["next_request"]["snapshot"], snapshot)
            self.assertEqual(source.call_count, 2)
            self.assertEqual(search(query, page=2, limit=2)["status"], "incomplete")
            self.assertEqual(search(query, page=2, limit=3, snapshot=snapshot)["status"], "incomplete")
            newest = rows.pop()
            second = search(query, page=2, limit=2, snapshot=snapshot)
            self.assertEqual([item["code"] for item in first["items"]], [113, 115])
            self.assertEqual([item["code"] for item in second["items"]], [100, 100])
            self.assertIsNone(second["items"][0]["published_at"])
            self.assertEqual(second["items"][0]["updated_at"], (now - timedelta(minutes=59)).isoformat())
            self.assertEqual(select_recent([first, second], now)["status"], "incomplete")
            third = search(query, page=3, limit=2, snapshot=snapshot)
            self.assertEqual(source.call_count, 2)
            rows.append(newest)
            self.assertEqual(select_recent([first, second, third], now),
                             {"status": "complete", "codes": ["115", "100"]})
            self.assertEqual(filing_handoff(
                lambda query, **kwargs: search(Query.model_validate(query), **kwargs), now),
                {"status": "complete", "codes": ["115", "100"]})
            self.assertEqual(select_recent([first, {**second, "snapshot": "changed"}], now)["status"],
                             "incomplete")
            with patch("property_mcp_impl.published_catalog.monotonic", return_value=float("inf")):
                self.assertEqual(search(query, page=2, limit=2, snapshot=snapshot)["status"], "incomplete")
            self.assertEqual(source.call_count, 4)
            rows[49:] = [raw(200 + n, n) for n in range(12)]
            result = search(query, page=1, limit=50)
            self.assertEqual(select_recent([result], now)["codes"], [str(n) for n in range(200, 210)])

        with patch("property_mcp_impl.published_catalog.get_source", side_effect=TimeoutError):
            self.assertEqual(search(query)["status"], "incomplete")

    def test_source_scan_and_band_boundaries(self):
        def raw(code, price, **extra):
            return {"_id": str(code), "code": code, "city": {"name": "تبریز"},
                    "propertyType": {"name": "آپارتمان"}, "tradeType": {"name": "فروش"},
                    "currentStatus": {"name": "منتشر شده"}, "isPublished": True,
                    "totalPrice": price, **extra}

        edges = [1, 10**10 - 1, *[n * 10**9 for n in (10, 15, 20, 25, 30, 35, 39, 40, 50, 60, 70, 90, 110)]]
        rows = [raw(100 + i, price) for i, price in enumerate(edges)]
        rows.extend([raw(501, -1), raw(502, None), raw(503, 1, city={"name": "تهران"}),
                     raw(504, 1, tradeType={"name": "رهن و اجاره"}), raw(505, 1, isRental=True),
                     raw(506, 1, isPublished=False), raw(507, 1, propertyType={"name": "مغازه"})])
        rows.append({**rows[0], "_id": "different-source-record"})
        source = {"list": rows, "totalPages": 1, "totalCount": len(rows)}
        with patch("property_mcp_impl.published_catalog.get_source", return_value=source):
            report = count_report(scan_catalog)
        self.assertEqual(report["status"], "complete")
        self.assertEqual([b["count"] for b in report["counts"]], [2] + [1] * 11)
        with patch("property_mcp_impl.published_catalog.get_source", return_value={**source, "totalCount": 50}):
            self.assertIsNone(count_report(scan_catalog)["counts"])
        text, png = render_report(report)
        self.assertIn("زیر ۱۰: 2", text)
        with Image.open(BytesIO(png)) as image:
            self.assertEqual(image.size, (880, 720))
            self.assertEqual(image.getpixel((0, 0)), (16, 28, 51))
            self.assertEqual(image.getpixel((113, 90)), (57, 217, 138))

    def test_public_preview_and_media_validation(self):
        code = "77777"
        link = f"https://melketabriz.com/p/{code}"
        preview = {"dry_run": True, "code": code, "image_count": 2,
                   "caption": f"آپارتمان نمونه | محله نمونه\n۹۰ متر | ۲ اتاق\n۱۰ میلیارد تومان\nکد {code}\n{link}"}
        urls = [f"https://advisor24.ir/property-media/{code}/{n}.jpg" for n in (2, 1)]
        payload = {"code": code, "images": urls, "property": {
            "is_published": True, "code": code, "raw": {"imageCount": 2}, "title": "آپارتمان نمونه"}}
        post = prepare_post(code, lambda _: preview, lambda _: payload)
        self.assertEqual(post["caption"], preview["caption"])
        self.assertEqual(post["photos"], urls)
        self.assertEqual(post["whatsapp"], "preview_ready")
        self.assertIn("whatsapp_multi_photo_preview_unverified", post["limitations"])
        with self.assertRaises(ValueError):
            prepare_post(code, lambda _: {**preview, "caption": preview["caption"] + "\n۰۹۱۲۳۴۵۶۷۸۹"},
                         lambda _: payload)
        with self.assertRaises(ValueError):
            prepare_post(code, lambda _: preview, lambda _: {**payload, "images": urls[::-1] + urls})
        call = Mock(side_effect=[{"id": -4, "type": "private"}, {"id": 5, "is_bot": True},
                                 {"user": {"id": 5}, "status": "administrator", "can_post_messages": True}])
        config = {"ADVISOR24_BALE_PUBLIC_SEND_ENABLED": "1", "ADVISOR24_BALE_PUBLIC_TOKEN": "fake",
                  "ADVISOR24_BALE_PUBLIC_CHANNEL_ID": "-4"}
        with patch.dict("os.environ", config), patch("property_mcp_impl.channel_posts.bale_call", call):
            self.assertIsNone(public_target())
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.db")
            send = Mock(return_value=[{"message_id": 7}, {"message_id": 8}])
            self.assertEqual(deliver_public(post, ledger, ("fake", "-4"), send), "sent")
            self.assertEqual(deliver_public(post, ledger, ("fake", "-4"), send), "already_sent")
            send.assert_called_once()
            media = send.call_args.kwargs["payload"]["media"]
            self.assertEqual([item["media"] for item in media], urls)
            self.assertEqual(media[0]["caption"], preview["caption"])

    def test_channel_and_part_retry_and_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.db"
            ledger = Ledger(path)
            successful = Mock(return_value=[1])
            failed = Mock(side_effect=[Rejected(), [2]])
            self.assertEqual(ledger.deliver("77777", "telegram", "post", [], successful), "sent")
            self.assertEqual(ledger.deliver("77777", "bale_public", "post", [], failed), "failed")
            ledger = Ledger(path)
            self.assertEqual(ledger.deliver("77777", "telegram", "post", [], successful), "already_sent")
            self.assertEqual(ledger.deliver("77777", "bale_public", "post", [], failed), "sent")
            successful.assert_called_once()
            unknown = Mock(side_effect=TimeoutError())
            self.assertEqual(ledger.deliver("77778", "bale_public", "post", [], unknown), "unknown")
            self.assertEqual(ledger.deliver("77778", "bale_public", "post", [], unknown), "reconciliation_required")
            unknown.assert_called_once()
            self.assertTrue(ledger.reconcile("77778", "bale_public", "post", receipt=[19]))
            self.assertEqual(ledger.deliver("77778", "bale_public", "post", [], unknown), "already_sent")
            report = count_report(lambda: {"77777": 1})
            ledger.save_report(report)
            report = ledger.report(report["report_id"])
            private_send = Mock(side_effect=[{"message_id": 1}, Rejected(), {"message_id": 2}])
            self.assertEqual(deliver_report(report, ledger, None, private_send)["status"], "destination_unverified")
            self.assertEqual(deliver_report(report, ledger, ("fake", "99"), private_send)["photo"], "failed")
            result = deliver_report(report, ledger, ("fake", "99"), private_send)
            self.assertEqual((result["text"], result["photo"]), ("already_sent", "sent"))
            self.assertEqual([c.args[1] for c in private_send.call_args_list], ["sendMessage", "sendPhoto", "sendPhoto"])
            self.assertIn("زیر ۱۰: 1", private_send.call_args_list[0].kwargs["payload"]["text"])
            self.assertTrue(private_send.call_args.kwargs["files"]["photo"][1].startswith(b"\x89PNG"))

    def test_filing_role_cannot_send_or_choose_destination(self):
        from core.org_core import Role
        with patch.dict("os.environ", {"PROPERTY_LOOKUP_API_KEY": "test-only"}):
            from property_mcp_impl.main import _require_marketing, mcp

        ctx = Mock()
        ctx.request_context.request.headers = {"authorization": "Bearer synthetic"}
        with patch("apps.web.org_core_routes.principal", return_value=Role.FILING_MANAGER):
            with self.assertRaises(PermissionError):
                _require_marketing(ctx)
            with patch.object(type(mcp), "get_context", return_value=ctx):
                with self.assertRaises(PermissionError):
                    asyncio.run(mcp.call_tool("publish_property_to_telegram", {"code": "77777"}))
        with self.assertRaisesRegex(ValueError, "unexpected tool argument"):
            asyncio.run(mcp.call_tool("send_private_filing_report", {"report_id": "test", "chat_id": "99"}))

    def test_mcp_schema_and_public_timestamp_serialization(self):
        from apps.web.property_api_routes import _public_property
        with patch.dict(os.environ, {"PROPERTY_LOOKUP_API_KEY": "test-only"}):
            from property_mcp_impl.main import _with_public_times, mcp

        fields = _with_public_times(_public_property({
            "code": "77777", **source_timestamps({"updatedAt": "2026-12-12T12:00:00+03:30"}),
        }))
        self.assertIsNone(fields["published_at"])
        self.assertEqual(fields["updated_at"], "2026-12-12T08:30:00+00:00")
        tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
        self.assertEqual(set(tools["send_private_filing_report"].inputSchema["properties"]), {"report_id"})
        self.assertEqual(set(tools["publish_property_to_bale"].inputSchema["properties"]), {"code", "dry_run"})
        if "get_filing_price_band_counts" in tools:
            self.assertTrue(tools["get_filing_price_band_counts"].annotations.readOnlyHint)

    def test_legacy_telegram_unknown_receipt_blocks_retry(self):
        with patch.dict(os.environ, {"PROPERTY_LOOKUP_API_KEY": "test-only"}):
            from property_mcp_impl.main import _record_telegram_delivery
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.db"
            with patch.dict(os.environ, {"ADVISOR24_PROPERTY_DELIVERY_DB": str(path)}), \
                    patch("property_mcp_impl.main._load_links", return_value={}), \
                    patch("property_mcp_impl.main.publish_property_to_telegram",
                          return_value={"ok": False, "error": "timeout"}) as sender:
                self.assertEqual(_record_telegram_delivery("77777")["status"], "unknown")
                self.assertEqual(_record_telegram_delivery("77777")["status"], "reconciliation_required")
                sender.assert_called_once_with("77777")


if __name__ == "__main__":
    unittest.main()
