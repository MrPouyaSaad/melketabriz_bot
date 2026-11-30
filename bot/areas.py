# bot/areas.py
"""دسته‌بندی ثابت مناطق تبریز برای جریان جست‌وجوی بودجه."""

from .constants import DIV, WIZARD_TOTAL
from .money import to_fa
from .texts import txt, TEXTS


# The IDs below are source IDs from the real melketabriz area catalog.  A few
# product labels are friendlier than their source names; those mappings are
# intentionally kept here so ``area_ids`` still contains only source IDs.
AREAS_GROUPS = {
    1: [
        ("ولیعصر", "614f7fb1a50555f0a54c3aa6"),
        ("الهی‌پرست", "614f7e4ca50555f0a54c39f3"),
        ("فردوس", "614f7cfea50555f0a54c38f4"),
        ("ائل‌گلی", "614f7dc5a50555f0a54c395c"),
        ("رشدیه", "614f7fbfa50555f0a54c3abe"),
        ("۳۵ متری سینا", "6172e7cb664468c3a5fc2684"),
    ],
    2: [
        ("آبرسان", "614f7d5ba50555f0a54c3941"),
        ("پرواز", "614f7d2ca50555f0a54c3924"),
        ("گلشهر", "614f7d20a50555f0a54c390c"),
        ("رجایی‌شهر", "614f7e06a50555f0a54c39a4"),
        ("سهند ائل‌گلی", "614f7e2aa50555f0a54c39d4"),
        ("زعفرانیه", "614ed19700cace6eac4f9df4"),
        ("ولیعصر جنوبی", "614f7dd3a50555f0a54c3974"),
        ("منظریه", "63c3bca24ae08378de7e6d94"),
        # Source name: دادگستری (ایل گلی)
        ("کوی دادگستری", "61615847728980e58661497e"),
        ("استانداری", "614f7f88a50555f0a54c3a5e"),
        ("سپهر صادرات", "614f7f9ea50555f0a54c3a76"),
        ("باغچه‌بان", "614f7cf7a50555f0a54c38dc"),
    ],
    3: [
        ("یاغچیان", "614f7ceca50555f0a54c38c4"),
        ("مرزداران", "614f7f7ca50555f0a54c3a2e"),
        ("فرشته شمالی", "61628bcd21718aef96b7bc70"),
        ("فرشته جنوبی", "61628bd821718aef96b7bc8a"),
        # Source name: توانیر
        ("توانیر جنوبی", "614f7fd8a50555f0a54c3aee"),
        ("نصر", "614f7f81a50555f0a54c3a46"),
        ("خاوران", "614f7eb2a50555f0a54c3a14"),
        # Source name: باغ فردوس
        ("باغ فردوس خاوران", "69fc5f365bdeaa4f4f086baa"),
        ("الهیه", "614f7fc7a50555f0a54c3ad6"),
        ("میرداماد", "614f7dffa50555f0a54c398c"),
    ],
    4: [
        ("جلالیه", "63e26a4db44615addb68a811"),
        ("باغمیشه", "614f7faba50555f0a54c3a8e"),
        ("ولی‌امر", "6150745aa50555f0a54c4a9a"),
        # Source name: گلکار
        ("توانیر شمالی", "61628c0921718aef96b7bca4"),
    ],
}

AREA_GROUP_LABELS = {
    1: "✨ ممتاز و فوق‌لوکس",
    2: "💎 لوکس و اعیان‌نشین",
    3: "🌟 مرغوب و متوسط رو به بالا",
    4: "🏡 متوسط و خوش‌نشین",
}


# ============================================================
#  ALL_AREAS
# ============================================================

ALL_AREAS: dict[str, dict] = {}
for _gid, _items in AREAS_GROUPS.items():
    for _name, _aid in _items:
        ALL_AREAS[_aid] = {"_id": _aid, "name": _name, "group": _gid}

AREA_NAMES_MAP = {aid: a["name"] for aid, a in ALL_AREAS.items()}


def area_name(aid: str) -> str:
    return AREA_NAMES_MAP.get(aid, aid)


def group_short_name(gid: int) -> str:
    items = AREAS_GROUPS.get(gid, [])
    return " - ".join(n for n, _ in items)


def group_short_name_with_number(gid: int) -> str:
    return f"{to_fa(gid)}: {group_short_name(gid)}"


def area_ids_for_groups(group_ids) -> list[str]:
    """Expand selected groups to the real source area ids, without duplicates."""
    result = []
    seen = set()
    for raw_gid in group_ids or []:
        try:
            gid = int(raw_gid)
        except (TypeError, ValueError):
            continue
        for _name, aid in AREAS_GROUPS.get(gid, []):
            if aid and aid not in seen:
                seen.add(aid)
                result.append(aid)
    return result


def all_area_ids() -> list[str]:
    """Return all known source area ids in stable group order."""
    return area_ids_for_groups(sorted(AREAS_GROUPS))


# ============================================================
#  متن‌های منو — کوتاه
# ============================================================

def build_groups_menu_text(state) -> str:
    return (
        "📍 *انتخاب منطقه موردنظر*\n\n"
        "برای راحتی انتخاب، مناطق تبریز را بر اساس کلاس منطقه دسته‌بندی کرده‌ایم:\n\n"
        "✨ *ممتاز و فوق‌لوکس (A+)*\n"
        "ولیعصر، الهی‌پرست، فردوس، ائل‌گلی، رشدیه، ۳۵ متری سینا\n\n"
        "💎 *لوکس و اعیان‌نشین (A)*\n"
        "آبرسان، پرواز، گلشهر، رجایی‌شهر، سهند ائل‌گلی، زعفرانیه، ولیعصر جنوبی، منظریه، کوی دادگستری، استانداری، سپهر صادرات، باغچه‌بان\n\n"
        "🌟 *مرغوب و متوسط رو به بالا (B+)*\n"
        "یاغچیان، مرزداران، فرشته شمالی، فرشته جنوبی، توانیر جنوبی، نصر، خاوران، باغ فردوس خاوران، الهیه، میرداماد\n\n"
        "🏡 *متوسط و خوش‌نشین (B)*\n"
        "جلالیه، باغمیشه، ولی‌امر، توانیر شمالی\n\n"
        "*یکی از دسته‌های زیر را انتخاب کنید:*"
    )


def build_areas_menu_text(state) -> str:
    """متن صفحه‌ی انتخاب مناطق — کوتاه."""
    selected = len(state.area_ids)
    lines = [
        "📍 *مناطق انتخاب‌شده*",
        DIV,
        "روی هر منطقه بزن تا انتخاب/حذف شود.",
        DIV,
        f"_(تا الان {to_fa(selected)} منطقه انتخاب شده)_",
    ]
    return "\n".join(lines)


# ============================================================
#  progress_text
# ============================================================

def progress_text(n: int, total: int) -> str:
    from .formatting import progress_text as _pt
    return _pt(n, total)
