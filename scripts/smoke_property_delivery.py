"""Unified delivery V2: isolated files/DB, synthetic rasters, fake Bale/API only."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import tracemalloc
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

TEMP = tempfile.TemporaryDirectory(prefix="advisor24-delivery-v2-")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(DATABASE_URL=f"sqlite:///{Path(TEMP.name).as_posix()}/test.db",
    BOT_RUNTIME_ID="delivery_test", BOT_DATA_DIR=TEMP.name, IMAGES_DIR=TEMP.name,
    BOT_SHARE_CACHE_FILE=str(Path(TEMP.name) / "share.json"))

import httpx
from PIL import Image
from baleRobot import AsyncBaleClient, BadRequest, InputFile, TimedOut, TooManyRequests, ServerError
from baleRobot.types.users import ResponseParameters
from bot import send, images, api_client
from bot.constants import MAX_PROPERTY_PHOTOS, MAX_PHOTOS

# A new unmocked requests path must never contact the configured real source.
NETWORK_GUARD = patch("requests.sessions.Session.request", side_effect=AssertionError("network forbidden in delivery tests"))
NETWORK_GUARD.start()


def raster(index=0, size=(48, 32), fmt="JPEG", **kwargs):
    output = io.BytesIO()
    Image.new("RGB", size, (index * 13 % 256, 70, 90)).save(output, fmt, **kwargs)
    return output.getvalue()


def property_row(count=0, code="123", **extra):
    return {"code": code, "title": f"ملک {code}", "space": 120, "price": 8_000_000_000,
        "images": [{"image": f"https://cdn.obizim.ir/properties/{code}/{i}.jpg", "id": str(i),
                    "propertyCode": code} for i in range(count)],
        "__image_cache_dir": str(Path(TEMP.name) / code),
        "__source_config": {"source_id": "fixture", "source_version": "1"}, **extra}


class FakeBale:
    def __init__(self):
        self.calls, self.failure, self.count, self.active, self.peak = [], None, 0, 0, 0

    async def _call(self, method, chat, value, kwargs):
        self.calls.append((method, chat, value, kwargs))
        if self.failure:
            exc, self.failure = self.failure, None
            raise exc
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.002)
        self.active -= 1
        def message():
            self.count += 1
            return SimpleNamespace(message_id=self.count)
        return [message() for _ in value] if method == "album" else message()

    async def send_media_group(self, chat, media, **kwargs):
        return await self._call("album", chat, media, kwargs)

    async def send_photo(self, chat, photo, **kwargs):
        return await self._call("photo", chat, photo, kwargs)

    async def send_message(self, chat, text, **kwargs):
        return await self._call("text", chat, text, kwargs)


class Media(unittest.TestCase):
    def test_gallery_cache_tenant_environment_source_isolation(self):
        source = {"__cache_bot_id": "tenant_a", "__cache_environment": "test", "source_id": "same", "source_version": "1"}
        original = api_client._versioned_image_cache_key("123", source)
        for key, value in (("__cache_bot_id", "tenant_b"), ("__cache_environment", "other"),
                           ("source_id", "other"), ("source_version", "2"), ("cache_generation", "2")):
            self.assertNotEqual(original, api_client._versioned_image_cache_key("123", {**source, key: value}))

    def test_single_cap_and_order_identity_primary(self):
        self.assertEqual(MAX_PHOTOS, MAX_PROPERTY_PHOTOS)
        prop = property_row(20)
        prop["images"].insert(1, dict(prop["images"][0]))
        prop["images"].insert(2, {"image": "https://cdn.obizim.ir/foreign.jpg", "propertyCode": "999"})
        prop["images"][9]["isPrimary"] = True
        selected = images.select_property_images(prop)
        self.assertEqual(len(selected), 10)
        self.assertTrue(selected[0]["isPrimary"])
        self.assertEqual(len({x["image"] for x in selected}), 10)
        self.assertNotIn("999", {x["propertyCode"] for x in selected})

    def test_duplicate_ids_and_canonical_urls(self):
        prop = property_row(1)
        prop["images"] += [{"image": "https://cdn.obizim.ir/another.jpg", "id": "0"},
                           {"image": prop["images"][0]["image"] + "#same"}]
        self.assertEqual(len(images.select_property_images(prop)), 1)

    def test_invalid_schemes_and_brand_images(self):
        prop = property_row()
        prop["images"] = ["file:///private", "http://cdn.obizim.ir/a.jpg", "//127.0.0.1/x",
                          "https://cdn.obizim.ir/avatar.jpg", "https://cdn.obizim.ir/properties/a.jpg"]
        self.assertEqual(len(images.select_property_images(prop)), 1)

    def test_original_bytes_no_upscale_or_recompression(self):
        for fmt in ("JPEG", "PNG"):
            content = raster(fmt=fmt)
            self.assertEqual(images.prepare_image_bytes(content), content)

    def test_resize_aspect_and_quality(self):
        content = images.prepare_image_bytes(raster(size=(3000, 1500)))
        with Image.open(io.BytesIO(content)) as image:
            self.assertEqual(image.size, (1920, 960))
            self.assertEqual(image.format, "JPEG")

    def test_exif_orientation(self):
        exif = Image.Exif(); exif[274] = 6
        content = images.prepare_image_bytes(raster(size=(80, 40), exif=exif))
        with Image.open(io.BytesIO(content)) as image:
            self.assertEqual(image.size, (40, 80))

    def test_invalid_formats_bytes_pixels(self):
        for bad in (b"<html>not an image</html>", raster(fmt="GIF")):
            with self.assertRaises(Exception):
                images.prepare_image_bytes(bad)
        with patch.object(images, "MAX_DOWNLOAD_BYTES", 10):
            with self.assertRaises(ValueError): images.prepare_image_bytes(raster())
        with patch.object(images, "MAX_IMAGE_PIXELS", 10):
            with self.assertRaises(ValueError): images.prepare_image_bytes(raster())

    def test_webp_conversion(self):
        result = images.prepare_image_bytes(raster(fmt="WEBP"))
        with Image.open(io.BytesIO(result)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (48, 32))

    def test_ssrf_origin_and_private_addresses(self):
        for url in ("file:///a", "https://evil.invalid/a", "https://cdn.obizim.ir:444/a",
                    "https://user:pass@cdn.obizim.ir/a", "https://www.melketabriz.com/api/image-proxy?url=http://127.0.0.1/x"):
            with self.assertRaises(ValueError): images.public_media_target(url)
        for address in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "::1"):
            with patch.object(socket, "getaddrinfo", return_value=[(0, 0, 0, "", (address, 443))]):
                with self.assertRaises(ValueError): images.public_media_target("https://cdn.obizim.ir/a.jpg")

    def test_dns_public_and_relative_path(self):
        with patch.object(socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]):
            parsed, address = images.public_media_target("https://cdn.obizim.ir/a.jpg")
        self.assertEqual(address, "8.8.8.8")
        self.assertEqual(images.media_url("/properties/a.jpg"), "https://cdn.obizim.ir/properties/a.jpg")
        for raw in ("../private", "//evil.invalid/a"):
            with self.assertRaises(ValueError): images.media_url(raw)

    def test_failed_photo_byte_duplicates_order_and_cache_scope(self):
        prop = property_row(5, code="dedup")
        def fetch(url, deadline):
            index = int(url.rsplit("/", 1)[1].split(".")[0])
            if index == 1: raise TimeoutError()
            return raster(2 if index == 3 else index)
        with patch.object(images, "public_media_target"), patch.object(images, "fetch_image_bytes", side_effect=fetch) as calls:
            paths, _ = images.download_property_images_sync(prop)
            self.assertEqual([x["id"] for x in prop["__prepared_image_origins"]], ["0", "2", "4"])
            self.assertEqual(len(paths), 3)
            first = paths[0]
            paths2, _ = images.download_property_images_sync(prop)
            self.assertEqual(paths2, paths)
            # Only the failed item is retried, not cached successes.
            self.assertEqual(calls.call_count, 6)
            prop["__source_config"]["source_id"] = "tenant_b"
            other, _ = images.download_property_images_sync(prop)
            self.assertNotEqual(first, other[0])

    def test_invalid_before_cap_does_not_hide_valid_eleventh(self):
        prop = property_row(11, code="eleventh")
        def fetch(url, deadline):
            index = int(url.rsplit("/", 1)[1].split(".")[0])
            return b"invalid" if index == 0 else raster(index)
        with patch.object(images, "public_media_target"), patch.object(images, "fetch_image_bytes", side_effect=fetch):
            paths, _ = images.download_property_images_sync(prop)
        self.assertEqual(len(paths), 10)
        self.assertEqual(prop["__prepared_image_origins"][-1]["id"], "10")

    def test_failed_resize_skips_and_resource_aggregate_bound(self):
        prop = property_row(4, code="resize-failure")
        with patch.object(images, "public_media_target"), patch.object(images, "fetch_image_bytes", return_value=raster()), \
             patch.object(images.ImageOps, "exif_transpose", side_effect=RuntimeError("resize")):
            # Compatible source is still usable without invoking resize.
            paths, _ = images.download_property_images_sync(prop)
            self.assertEqual(len(paths), 1)  # byte-identical photos deduped
        with patch.object(images, "MAX_PROPERTY_BYTES", 1), patch.object(images, "public_media_target"), \
             patch.object(images, "fetch_image_bytes", return_value=raster()):
            self.assertEqual(images.download_property_images_sync(property_row(1, code="bounded"))[0], [])

    def test_code_bound_html_no_related_listing_images(self):
        html = json.dumps({"code": "999", "isPublished": True, "images": ["https://cdn.obizim.ir/foreign.jpg"]})
        html += json.dumps({"code": "123", "isPublished": True, "images": ["https://cdn.obizim.ir/own.jpg"]})
        self.assertEqual(api_client._code_bound_page_images(html, "123"), [{"image": "https://cdn.obizim.ir/own.jpg"}])
        self.assertEqual(api_client._code_bound_page_images('"isPublished":true <img src="https://cdn.obizim.ir/properties/unknown.jpg">', "123"), [])

    def test_gallery_exact_code_api_first_discovers_ten(self):
        data = {"status": True, "data": {"list": [{"code": "999", "isPublished": True, "images": ["foreign"]},
                    {"code": "123", "isPublished": True, "images": property_row(10)["images"]}]}}
        with patch.object(api_client, "_cached_images_v2", return_value=[]), \
             patch.object(api_client, "_property_api_get", return_value=data) as source, \
             patch.object(api_client, "_cache_images_v2"), patch.object(api_client, "_record_metric"), \
             patch.object(api_client, "fetch_images_from_html") as html:
            result = api_client.fetch_images_by_code("123", source={"source_id": "fixture"})
        self.assertEqual(len(result), 10)
        source.assert_called_once()
        html.assert_not_called()

    def test_pinned_transport_redirect_and_byte_bounds(self):
        class Response:
            def __init__(self, status=200, headers=None, content=b"abc"):
                self.status, self.headers, self.content = status, headers or {}, content
            def read(self, *args, **kwargs):
                value, self.content = self.content, b""
                return value
            def close(self): pass
        class Pool:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def urlopen(self, *args, **kwargs): return responses.pop(0)
        responses = [Response()]
        with patch.object(socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), \
             patch.object(images.urllib3, "HTTPSConnectionPool", return_value=Pool()) as pool:
            result = images.fetch_image_bytes("https://cdn.obizim.ir/test.jpg", time.monotonic()+2)
            self.assertEqual(result, b"abc")
            self.assertEqual(pool.call_args.args[0], "8.8.8.8")
            self.assertEqual(pool.call_args.kwargs["server_hostname"], "cdn.obizim.ir")
            responses = [Response(302, {"Location": "https://evil.invalid/a"})]
            with self.assertRaises(ValueError): images.fetch_image_bytes("https://cdn.obizim.ir/a", time.monotonic()+2)
            responses = [Response(headers={"Content-Length": str(images.MAX_DOWNLOAD_BYTES+1)})]
            with self.assertRaises(ValueError): images.fetch_image_bytes("https://cdn.obizim.ir/a", time.monotonic()+2)
            responses = [Response(status=404)]
            with self.assertRaises(ValueError): images.fetch_image_bytes("https://cdn.obizim.ir/a", time.monotonic()+2)
            responses = [Response(content=b"0123456789")]
            with patch.object(images, "MAX_DOWNLOAD_BYTES", 5):
                with self.assertRaises(ValueError): images.fetch_image_bytes("https://cdn.obizim.ir/a", time.monotonic()+2)

    def test_deadline_and_resize_failure_drop_only_bad_image(self):
        with patch.object(images, "public_media_target"):
            with self.assertRaises(TimeoutError):
                images.fetch_image_bytes("https://cdn.obizim.ir/a", time.monotonic()-1)
        prop = property_row(2, code="real-resize-error")
        def fetch(url, deadline):
            return raster(size=(2100, 1200)) if url.endswith("0.jpg") else raster()
        with patch.object(images, "public_media_target"), patch.object(images, "fetch_image_bytes", side_effect=fetch), \
             patch.object(images.ImageOps, "exif_transpose", side_effect=RuntimeError("resize failed")):
            paths, _ = images.download_property_images_sync(prop)
        self.assertEqual(len(paths), 1)
        self.assertEqual(prop["__prepared_image_origins"][0]["id"], "1")


class Delivery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old = send.get_client()
        self.client = FakeBale()
        send.set_client(self.client)
        self.patches = [patch.object(send, "fetch_share_template", return_value=None),
            patch.object(api_client, "fetch_images_by_code", side_effect=lambda code, *args: property_row(10, code)["images"]),
            patch.object(images, "public_media_target"),
            patch.object(images, "fetch_image_bytes", side_effect=lambda url, deadline: raster(int(url.rsplit("/", 1)[1].split(".")[0])))]
        for item in self.patches: item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches): item.stop()
        send.set_client(self.old)

    async def test_all_counts_one_album_or_single_or_text(self):
        for count in (0, 1, 2, 5, 8, 9, 10, 11, 20):
            with self.subTest(count=count):
                self.client.calls.clear()
                prop = property_row(count, code=f"count{count}")
                result = await send.send_property(prop, 42, resolve_gallery=False)
                self.assertTrue(result.ok, result)
                self.assertEqual(result.photo_count, min(count, 10))
                self.assertEqual(len(self.client.calls), 1)
                method, chat, payload, kwargs = self.client.calls[0]
                self.assertEqual(method, "album" if count >= 2 else "photo" if count else "text")
                if count >= 2:
                    self.assertEqual(len(payload), min(count, 10))
                    self.assertTrue(payload[0].caption)
                    self.assertTrue(all(item.caption is None for item in payload[1:]))
                    self.assertEqual(len(result.message_ids), min(count, 10))

    async def test_summary_one_loads_complete_gallery(self):
        result = await send.send_property(property_row(1), 42)
        self.assertEqual(result.photo_count, 10)
        self.assertEqual(self.client.calls[0][0], "album")

    async def test_stale_prepared_single_does_not_limit_gallery(self):
        prop = property_row(10, __prepared_image_paths=["untrusted-local-file"])
        self.assertEqual((await send.send_property(prop, 42)).photo_count, 10)

    async def test_album_buttons_one_followup_with_payload_preserved(self):
        buttons = {"inline_keyboard": [[{"text": "بازدید", "callback_data": "visit_123"},
                   {"text": "مشاوره", "callback_data": "consult_123"}]]}
        result = await send.send_property(property_row(2), 42, resolve_gallery=False,
            reply_markup=buttons, actions_text="انتخاب اقدام")
        self.assertEqual([c[0] for c in self.client.calls], ["album", "text"])
        self.assertEqual(self.client.calls[-1][3]["reply_markup"], buttons)
        self.assertEqual(len(result.message_ids), 3)

    async def test_single_photo_inline_keyboard_no_extra_message(self):
        await send.send_property(property_row(1), 42, resolve_gallery=False, reply_markup={"test": "visit_123"})
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.client.calls[0][3]["reply_markup"], {"test": "visit_123"})

    async def test_caption_overflow_no_silent_truncation(self):
        text = "شرح مهم " * 250
        result = await send.send_property(property_row(2), 42, caption=text, resolve_gallery=False, reply_markup={"action": "x"})
        self.assertTrue(result.ok)
        self.assertIsNone(self.client.calls[0][2][0].caption)
        self.assertTrue(self.client.calls[1][2].startswith(text))
        self.assertEqual(len(self.client.calls), 2)

    async def test_oversized_text_preserves_every_character(self):
        text = "📸الف" * 2000
        await send.send_property(property_row(), 42, caption=text, resolve_gallery=False)
        self.assertEqual("".join(call[2] for call in self.client.calls), text)
        self.assertTrue(all(send._length(call[2]) <= 4096 for call in self.client.calls))

    async def test_429_bounded_safe_retry(self):
        self.client.failure = TooManyRequests(error_code=429, parameters=ResponseParameters(retry_after=1))
        result = await send.send_property(property_row(2), 42, resolve_gallery=False)
        self.assertTrue(result.ok)
        self.assertEqual([call[0] for call in self.client.calls], ["album", "album"])

    async def test_long_rate_limit_not_replayed(self):
        self.client.failure = TooManyRequests(error_code=429, parameters=ResponseParameters(retry_after=30))
        result = await send.send_property(property_row(2), 42, resolve_gallery=False)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.retry_after, 30)
        self.assertEqual(len(self.client.calls), 1)

    async def test_upload_timeout_never_falls_back_or_retries(self):
        self.client.failure = TimedOut("unknown upload outcome")
        result = await send.send_property(property_row(2), 42, resolve_gallery=False)
        self.assertEqual(result.status, "uncertain")
        self.assertEqual([call[0] for call in self.client.calls], ["album"])

    async def test_server_error_unknown_no_replay(self):
        self.client.failure = ServerError(error_code=503)
        result = await send.send_property(property_row(2), 42, resolve_gallery=False)
        self.assertEqual(result.status, "uncertain")
        self.assertEqual(len(self.client.calls), 1)

    async def test_album_explicit_rejection_classified(self):
        self.client.failure = BadRequest(error_code=400)
        result = await send.send_property(property_row(2), 42, resolve_gallery=False)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(len(self.client.calls), 1)

    async def test_gallery_timeout_preserves_summary(self):
        with patch.object(api_client, "fetch_images_by_code", side_effect=TimeoutError):
            result = await send.send_property(property_row(1), 42)
        self.assertEqual(result.photo_count, 1)
        self.assertIn("gallery_unavailable", result.warnings)

    async def test_no_usable_images_text_fallback(self):
        with patch.object(images, "fetch_image_bytes", side_effect=TimeoutError):
            result = await send.send_property(property_row(2, code="badphotos"), 42, resolve_gallery=False)
        self.assertEqual(result.mode, "text")

    async def test_failed_preparation_does_not_lose_description(self):
        with patch.object(images, "download_property_images_sync", side_effect=RuntimeError):
            result = await send.send_property(property_row(2), 42, caption="شرح واقعی", resolve_gallery=False)
        self.assertEqual(result.mode, "text")
        self.assertEqual(self.client.calls[0][2], "شرح واقعی")

    async def test_partial_album_response_is_uncertain_with_ids(self):
        with patch.object(self.client, "send_media_group", AsyncMock(return_value=[SimpleNamespace(message_id=7)])):
            result = await send.send_property(property_row(2), 42, resolve_gallery=False)
        self.assertEqual(result.status, "uncertain")
        self.assertEqual(result.message_ids, ("7",))

    async def test_cancel_disconnect_no_fallback_traffic(self):
        entered = asyncio.Event()
        async def hang(*args):
            entered.set()
            await asyncio.Event().wait()
        with patch.object(self.client, "send_media_group", side_effect=hang):
            task = asyncio.create_task(send.send_property(property_row(2), 42, resolve_gallery=False))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(self.client.calls, [])

    async def test_multi_code_independent_albums(self):
        for code in ("111", "222"):
            await send.send_property(property_row(2, code), 42, caption=f"کد {code}", resolve_gallery=False)
        self.assertEqual(len(self.client.calls), 2)
        self.assertEqual(self.client.calls[0][2][0].caption, "کد 111")
        self.assertEqual(self.client.calls[1][2][0].caption, "کد 222")

    async def test_real_code_flow_multicode_actions_and_context(self):
        from bot.flows import code as flow
        from bot.state import UserState
        state = UserState(code_step="waiting")
        with patch.object(flow, "fetch_property_by_code", side_effect=lambda code: property_row(2, code)), \
             patch.object(flow, "typing", AsyncMock()), patch.object(flow, "notify_admins", AsyncMock()):
            await flow.handle(42, state, "۱۲۳، ۴۵۶، ۱۲۳")
        albums = [call for call in self.client.calls if call[0] == "album"]
        self.assertEqual(len(albums), 2)
        self.assertEqual(state.code_prop["code"], "456")
        self.assertIn("123", state.shown)
        self.assertIn("456", state.shown)
        controls = [str(call[3].get("reply_markup")) for call in self.client.calls if call[0] == "text"]
        self.assertTrue(any("visit_123" in value for value in controls))
        self.assertTrue(any("visit_456" in value for value in controls))

    async def test_code_caption_overflow_and_actions_share_one_followup(self):
        from bot.flows import code as flow
        from bot.state import UserState
        with patch.object(flow, "fetch_property_by_code", return_value=property_row(2)), \
             patch.object(flow, "typing", AsyncMock()), patch.object(flow, "notify_admins", AsyncMock()), \
             patch.object(send, "format_property_local", return_value="توضیح " * 300):
            await flow.handle(42, UserState(code_step="waiting"), "123")
        methods = [call[0] for call in self.client.calls]
        self.assertEqual(methods, ["text", "album", "text"])
        self.assertIn("visit_123", str(self.client.calls[-1][3]["reply_markup"]))
        self.assertIn(("توضیح " * 300).rstrip(), self.client.calls[-1][2])

    async def test_story_preview_reuses_sender_and_existing_controls(self):
        from bot.flows import story as flow
        from bot.state import UserState
        with patch.object(flow, "fetch_property_by_code", return_value=property_row(2)), \
             patch.object(flow, "typing", AsyncMock()):
            await flow.handle(42, UserState(story_step="waiting"), "123")
        self.assertEqual([call[0] for call in self.client.calls], ["text", "album", "text"])
        self.assertIn("story_123", str(self.client.calls[-1][3]["reply_markup"]))
        self.assertIn("visit_123", str(self.client.calls[-1][3]["reply_markup"]))

    async def test_real_search_batch_cached_collection_order(self):
        from bot.flows import search
        from bot.state import UserState
        state = UserState(send_buffer=[property_row(2, "111"), property_row(2, "222")])
        with patch.object(search._const, "SEND_DELAY", 0):
            result = await search._send_batch(state, 42)
        self.assertEqual(result, (2, 0, False))
        albums = [call for call in self.client.calls if call[0] == "album"]
        self.assertEqual(len(albums), 2)
        self.assertIn("۱۱۱", albums[0][2][0].caption)
        self.assertIn("۲۲۲", albums[1][2][0].caption)

    async def test_search_does_not_count_uncertain_delivery_as_success(self):
        from bot.flows import search
        from bot.state import UserState
        state = UserState(send_buffer=[property_row(2, "123")])
        self.client.failure = TimedOut("unknown")
        with patch.object(search._const, "SEND_DELAY", 0):
            result = await search._send_batch(state, 42)
        self.assertEqual(result, (0, 1, False))
        self.assertEqual(len(self.client.calls), 1)

    async def test_concurrent_sends_bounded_and_event_loop_responsive(self):
        def slow(prop, limit):
            time.sleep(.08)
            return [InputFile(raster(i), filename="property.jpg") for i in range(10)]
        gaps, last = [], time.perf_counter()
        async def heartbeat():
            nonlocal last
            for _ in range(100):
                await asyncio.sleep(.005)
                now = time.perf_counter(); gaps.append(now-last); last = now
        tracemalloc.start()
        started = time.perf_counter()
        with patch.object(send, "_prepare_uploads", side_effect=slow):
            results = await asyncio.gather(heartbeat(), *[send.send_property(property_row(10, str(i)), i,
                caption=f"ملک {i}", resolve_gallery=False) for i in range(8)])
        elapsed = time.perf_counter()-started
        _, peak = tracemalloc.get_traced_memory(); tracemalloc.stop()
        self.assertTrue(all(value.ok for value in results[1:]))
        self.assertLessEqual(self.client.peak, 2)
        self.assertLess(max(gaps), .25)
        print(f"DELIVERY_BENCH sends=8 photos=80 mock_prepare_ms=80 elapsed_ms={elapsed*1000:.2f} heartbeat_max_ms={max(gaps)*1000:.2f} python_peak_bytes={peak}")

    async def test_backpressure_bounded_pending(self):
        budget = send._limits.setdefault(asyncio.get_running_loop(), send._LoopBudget())
        budget.pending = send.MAX_PENDING_SENDS
        result = await send.send_property(property_row(2), 42)
        self.assertEqual(result.status, "busy")
        self.assertEqual(self.client.calls, [])
        budget.pending = 0

    async def test_cancel_during_preparation_holds_slot_until_thread_finishes(self):
        import threading
        loop, entered, release = asyncio.get_running_loop(), asyncio.Event(), threading.Event()
        def slow(prop, limit):
            loop.call_soon_threadsafe(entered.set)
            release.wait(timeout=2)
            return [InputFile(raster(), filename="photo.jpg")]
        with patch.object(send, "_prepare_uploads", side_effect=slow):
            task = asyncio.create_task(send.send_property(property_row(1), 42, caption="ملک", resolve_gallery=False))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
            self.assertEqual(send._limits[loop].preparation._value, 1)
            release.set()
            for _ in range(100):
                if send._limits[loop].preparation._value == 2: break
                await asyncio.sleep(.005)
            self.assertEqual(send._limits[loop].preparation._value, 2)
        self.assertEqual(self.client.calls, [])

    async def test_actual_sdk_multipart_album_and_timeout_no_retry(self):
        requests = []
        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"ok": True, "result": [{"message_id": i, "chat": {"id": 42, "type": "private"}, "date": 1} for i in range(10)]})
        client = AsyncBaleClient("test-only", auto_retry=False, transport=httpx.MockTransport(respond))
        try:
            result = await send.deliver_property_media(client, 42, "123", "کد 123",
                [InputFile(raster(i), filename="photo.jpg") for i in range(10)])
            self.assertTrue(result.ok)
            self.assertEqual(len(requests), 1)
            self.assertTrue(requests[0].url.path.endswith("sendMediaGroup"))
            self.assertEqual(requests[0].content.count(b'filename="photo.jpg"'), 10)
        finally:
            await client.aclose()
        requests.clear()
        def timeout(request):
            requests.append(request)
            raise httpx.ReadTimeout("mock upload timeout")
        client = AsyncBaleClient("test-only", auto_retry=False, transport=httpx.MockTransport(timeout))
        try:
            result = await send.deliver_property_media(client, 42, "123", "property", [InputFile(raster(), filename="photo.jpg")]*2)
            self.assertEqual(result.status, "uncertain")
            self.assertEqual(len(requests), 1)
        finally:
            await client.aclose()


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    from core.db import engine
    engine.dispose()
    images.shutdown()
    NETWORK_GUARD.stop()
    TEMP.cleanup()
    sys.exit(0 if result.wasSuccessful() else 1)
