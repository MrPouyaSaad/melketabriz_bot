"""Auto-detection of the special story template by allowlisted phone number.

09364386426 -> «fati» (purple gradient overlay + MELKETABRIZ logo + Instagram handle
+ the same 3 property features as the original design).
Every other allowlisted phone -> «default» (original story frame).
"""
import unittest
from pathlib import Path

from ai_chat.core.ai_chat_story_access import (
    DEFAULT_STORY_DESIGN,
    SPECIAL_STORY_DESIGN_PHONES,
    story_design_for_phone,
)
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


class StoryDesignTests(unittest.TestCase):
    def test_special_phone_gets_fati_design(self):
        self.assertEqual(story_design_for_phone("09364386426"), "fati")
        # Persian / Arabic digits and +98 / spaces normalize to the same phone.
        self.assertEqual(story_design_for_phone("۰۹۳۶۴۳۸۶۴۲۶"), "fati")
        self.assertEqual(story_design_for_phone("+98 936 438 6426"), "fati")
        self.assertEqual(story_design_for_phone("00989364386426"), "fati")

    def test_other_and_invalid_phones_get_default(self):
        for value in ("09129998877", "09364386427", "", None, "not-a-phone", "12345"):
            self.assertEqual(story_design_for_phone(value), DEFAULT_STORY_DESIGN, value)

    def test_special_mapping_is_single_phone(self):
        self.assertEqual(SPECIAL_STORY_DESIGN_PHONES, {"09364386426": "fati"})

    def test_fati_frame_asset_is_transparent_1080x1920(self):
        frame = ROOT / "assets/images/web/media/ahmadi/story-frame-fati.png"
        self.assertTrue(frame.is_file(), "missing fati frame asset")
        im = Image.open(frame).convert("RGBA")
        self.assertEqual(im.size, (1080, 1920))
        alpha = im.getchannel("A")
        w, h = im.size
        # Middle band is transparent (photo shows through), top/bottom opaque.
        self.assertLess(alpha.getpixel((w // 2, int(h * 0.55))), 8)
        self.assertGreater(alpha.getpixel((w // 2, 0)), 200)
        self.assertGreater(alpha.getpixel((w // 2, h - 1)), 200)

    def test_frontend_uses_design_key_and_frame(self):
        js = (ROOT / "ai_chat/web/static/js/ai-chat.js").read_text(encoding="utf-8")
        self.assertIn("storyDesign = allowed && data.story_design === 'fati'", js)
        self.assertIn("options.design = storyDesign", js)
        self.assertIn("if (options.design === 'fati')", js)
        self.assertIn("story-frame-fati.png", js)
        self.assertIn("story-frame.png", js)  # original design preserved
        # Both designs share the same 3-feature renderer.
        self.assertIn("function storyFeatures(full)", js)
        self.assertIn("function drawStoryFeatures(features,y,pill)", js)
        self.assertGreaterEqual(js.count("drawStoryFeatures(storyFeatures(full)"), 2)

    def test_access_endpoints_expose_story_design(self):
        routes = (ROOT / "ai_chat/web/ai_chat_routes.py").read_text(encoding="utf-8")
        self.assertIn("story_design_for_phone", routes)
        self.assertIn('"story_design": story_design_for_phone(phone)', routes)
        self.assertIn('"story_design": story_design_for_phone(sess["phone"])', routes)

    def test_ios_story_download_uses_native_save_path(self):
        js = (ROOT / "ai_chat/web/static/js/ai-chat.js").read_text(encoding="utf-8")
        # iOS cannot save a data: URL via <a download>; the button must go through
        # the native share sheet / long-press paths instead of a plain link.
        self.assertIn("storyDataUrlToFile", js)
        self.assertIn("isIOSDevice()", js)
        self.assertIn("navigator.share({files: [file]", js)
        self.assertIn("saveStoryImage(dataUrl, downloadFile, download)", js)
        self.assertIn("event.preventDefault();", js)
        self.assertIn("story-preview-ios-hint", js)
        css = (ROOT / "ai_chat/web/static/css/ai-chat.css").read_text(encoding="utf-8")
        self.assertIn(".story-preview-ios-hint", css)


if __name__ == "__main__":
    unittest.main()
