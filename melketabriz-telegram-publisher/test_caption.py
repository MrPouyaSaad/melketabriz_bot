"""Offline acceptance checks for the Telegram caption formatter."""
import unittest

from caption import format_property_caption


class CaptionTests(unittest.TestCase):
    def test_complete_caption_uses_sources_and_fixed_order(self):
        prop = {
            "code": 61357,
            "title": "فروش آپارتمان مسکونی ۱۸۵ متری",
            "trade_type": "فروش",
            "ptype": "آپارتمان مسکونی",
            "area": "زعفرانیه",
            "space": 185,
            "floor": 3,
            "rooms": 2,
            "total_floors": 5,
            "units_per_floor": 1,
            "year": 1403,
            "direction": "شمالی",
            "build_type": "شخصی ساز",
            "doc_type": "شش دانگ",
            "amenities": ["آسانسور", "پارکینگ"],
            "full_link": "https://www.melketabriz.com/p/61357",
        }
        template = "💥 فروش آپارتمان مسکونی ۱۸۵ متری\n🌟 مشخصات ملک:\n🔸 معاوضه: مایل نیستم\n🔸 آسانسور | پارکینگ"
        caption = format_property_caption(prop, share_template=template,
                                           contact_name="مهندس احمدی", contact_phone="09143148717")
        lines = caption.splitlines()
        self.assertEqual(lines[0], "🏡 فروش آپارتمان مسکونی در زعفرانیه")
        self.assertIn("🔸 متراژ: ۱۸۵ مترمربع | طبقه: ۳ | تعداد اتاق: ۲", lines)
        self.assertIn("🔸 کل طبقات: ۵ طبقه | تعداد واحد در طبقه: ۱ واحد | سال ساخت: ۱۴۰۳", lines)
        self.assertIn("🔸 موقعیت: شمالی | نوع ساخت: شخصی ساز | نوع سند: شش دانگ", lines)
        self.assertIn("🔸 معاوضه: مایل نیستم", lines)
        self.assertIn("🔸 آسانسور | پارکینگ", lines)
        self.assertIn("https://www.melketabriz.com/p/61357", lines)
        self.assertNotRegex(caption, r"\\n|&#x[0-9a-f]+;|<[^>]+>")

    def test_missing_values_are_omitted(self):
        prop = {"code": "61357", "title": "فروش آپارتمان", "trade_type": "فروش",
                "ptype": "آپارتمان", "area": "زعفرانیه", "space": 185,
                "full_link": "https://www.melketabriz.com/p/61357"}
        caption = format_property_caption(prop, share_template="💥 فروش آپارتمان\n🔸 پارکینگ: ندارد")
        self.assertIn("🔸 متراژ: ۱۸۵ مترمربع", caption)
        self.assertNotIn("طبقه:", caption)
        self.assertNotIn("سال ساخت:", caption)
        self.assertNotIn("معاوضه:", caption)
        self.assertNotIn("پارکینگ", caption)

    def test_share_template_supplies_fields_missing_from_mcp(self):
        prop = {"code": "61357", "area": "زعفرانیه",
                "full_link": "https://www.melketabriz.com/p/61357"}
        template = (
            "💥 فروش آپارتمان مسکونی در زعفرانیه\n"
            "🌟 مشخصات ملک:\n"
            "🔸 متراژ: 185 مترمربع | طبقه: 3 | تعداد اتاق: 2\n"
            "🔸 کل طبقات: 5 طبقه | تعداد واحد در طبقه: 1 واحد | سال ساخت: 1403\n"
            "🔸 موقعیت: شمالی | نوع ساخت: شخصی ساز | نوع سند: شش دانگ\n"
            "🔸 آسانسور | پارکینگ"
        )
        caption = format_property_caption(prop, share_template=template)
        self.assertIn("🔸 متراژ: ۱۸۵ مترمربع | طبقه: ۳ | تعداد اتاق: ۲", caption)
        self.assertIn("🔸 کل طبقات: ۵ طبقه | تعداد واحد در طبقه: ۱ واحد | سال ساخت: ۱۴۰۳", caption)
        self.assertIn("🔸 موقعیت: شمالی | نوع ساخت: شخصی ساز | نوع سند: شش دانگ", caption)
        self.assertIn("🔸 آسانسور | پارکینگ", caption)

    def test_title_requires_source_location_and_code(self):
        with self.assertRaisesRegex(ValueError, "عنوان آگهی"):
            format_property_caption({"code": "61357", "title": "فروش آپارتمان"}, share_template="متن")


if __name__ == "__main__":
    unittest.main()
