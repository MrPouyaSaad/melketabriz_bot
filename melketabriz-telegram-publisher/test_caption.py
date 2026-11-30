"""Offline acceptance checks for the Telegram caption formatter."""
import unittest

from caption import format_property_caption, property_price_status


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

    def test_known_sale_codes_keep_live_property_api_prices(self):
        # Read-only get_property snapshots used for regression of the reported codes.
        samples = {
            "58501": (24500000000, 173758865),
            "42952": (22000000000, 176000000),
        }
        for code, (price, price_per_meter) in samples.items():
            with self.subTest(code=code):
                prop = {
                    "code": code, "title": "فروش آپارتمان", "area": "تبریز",
                    "trade_type": "فروش", "ptype": "آپارتمان", "space": 100,
                    "price": price, "price_per_meter": price_per_meter,
                }
                caption = format_property_caption(prop)
                price_line = f"💰 قیمت: {price:,}".translate(str.maketrans("0123456789,", "۰۱۲۳۴۵۶۷۸۹٬")) + " تومان"
                meter_line = f"📊 هر متر: {price_per_meter:,}".translate(str.maketrans("0123456789,", "۰۱۲۳۴۵۶۷۸۹٬")) + " تومان"
                self.assertIn(price_line, caption)
                self.assertIn(meter_line, caption)
                self.assertIn(f"┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈\n\n{price_line}\n\n{meter_line}", caption)
                self.assertEqual(property_price_status(prop), {
                    "type": "sale", "price": True, "price_per_meter": True,
                })

    def test_rental_uses_only_positive_deposit_and_rent(self):
        prop = {
            "code": "70001", "title": "اجاره آپارتمان", "area": "تبریز",
            "trade_type": "اجاره", "ptype": "آپارتمان", "is_rental": True,
            "deposit": 1200000000, "rent": 25000000,
            "price": 9900000000, "price_per_meter": 123456,
        }
        caption = format_property_caption(prop)
        self.assertIn("💰 ودیعه: ۱٬۲۰۰٬۰۰۰٬۰۰۰ تومان", caption)
        self.assertIn("📊 اجاره: ۲۵٬۰۰۰٬۰۰۰ تومان", caption)
        self.assertNotIn("قیمت:", caption)
        self.assertNotIn("هر متر:", caption)

    def test_missing_zero_null_and_invalid_prices_are_omitted(self):
        prop = {
            "code": "70002", "title": "فروش آپارتمان", "area": "تبریز",
            "trade_type": "فروش", "ptype": "آپارتمان", "price": 0,
            "price_per_meter": None,
        }
        caption = format_property_caption(prop)
        self.assertNotIn("💰 قیمت:", caption)
        self.assertNotIn("📊 هر متر:", caption)
        self.assertEqual(property_price_status(prop), {
            "type": "sale", "price": False, "price_per_meter": False,
        })
        prop["price"] = "نامشخص"
        prop["price_per_meter"] = "NaN"
        self.assertNotIn("قیمت:", format_property_caption(prop))

    def test_large_prices_are_grouped_without_rounding(self):
        prop = {
            "code": "70003", "title": "فروش آپارتمان", "area": "تبریز",
            "trade_type": "فروش", "ptype": "آپارتمان",
            "price": 123456789012345678901,
            "price_per_meter": 9876543210987654321,
        }
        caption = format_property_caption(prop)
        self.assertIn("💰 قیمت: ۱۲۳٬۴۵۶٬۷۸۹٬۰۱۲٬۳۴۵٬۶۷۸٬۹۰۱ تومان", caption)
        self.assertIn("📊 هر متر: ۹٬۸۷۶٬۵۴۳٬۲۱۰٬۹۸۷٬۶۵۴٬۳۲۱ تومان", caption)

    def test_persian_numeric_strings_are_normalized_exactly(self):
        prop = {
            "code": "70004", "title": "فروش آپارتمان", "area": "تبریز",
            "trade_type": "فروش", "ptype": "آپارتمان",
            "price": "۲۴٬۵۰۰٬۰۰۰٬۰۰۰", "price_per_meter": "۱۷۳٬۷۵۸٬۸۶۵",
        }
        caption = format_property_caption(prop)
        self.assertIn("💰 قیمت: ۲۴٬۵۰۰٬۰۰۰٬۰۰۰ تومان", caption)
        self.assertIn("📊 هر متر: ۱۷۳٬۷۵۸٬۸۶۵ تومان", caption)


if __name__ == "__main__":
    unittest.main()
