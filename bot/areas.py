# bot/areas.py
"""
گروه‌های مناطق + ساخت متن صفحه‌ی انتخاب.
۱۲ گزینه — متن کوتاه، اسم مناطق در دکمه‌ها.
"""

from .constants import DIV, WIZARD_TOTAL
from .money import to_fa
from .texts import txt, TEXTS


# ============================================================
#  ۱۲ گزینه
# ============================================================

AREAS_GROUPS = {
    1: [
        ("ولیعصر", "614f7fb1a50555f0a54c3aa6"),
        ("الهی پرست", "614f7e4ca50555f0a54c39f3"),
        ("فردوس", "614f7cfea50555f0a54c38f4"),
    ],
    2: [
        ("ائل گلی", "614f7dc5a50555f0a54c395c"),
        ("۳۵ متری سینا", "6172e7cb664468c3a5fc2684"),
    ],
    3: [
        ("رشدیه", "614f7fbfa50555f0a54c3abe"),
    ],
    4: [
        ("گلشهر", "614f7d20a50555f0a54c390c"),
        ("پرواز", "614f7d2ca50555f0a54c3924"),
        ("رجایی شهر", "614f7e06a50555f0a54c39a4"),
        ("سهند (ائل گلی)", "614f7e2aa50555f0a54c39d4"),
    ],
    5: [
        ("ویلاشهر", "614f7e0ea50555f0a54c39bc"),
        ("میرداماد", "614f7dffa50555f0a54c398c"),
        ("یاغچیان", "614f7ceca50555f0a54c38c4"),
    ],
    6: [
        ("باغچه بان", "614f7cf7a50555f0a54c38dc"),
        ("زعفرانیه", "614ed19700cace6eac4f9df4"),
        ("ولیعصر جنوبی", "614f7dd3a50555f0a54c3974"),
    ],
    7: [
        ("توانیر", "614f7fd8a50555f0a54c3aee"),
        ("گلکار", "61628c0921718aef96b7bca4"),
    ],
    8: [
        ("خاوران", "614f7eb2a50555f0a54c3a14"),
        ("نصر", "614f7f81a50555f0a54c3a46"),
        ("استانداری", "614f7f88a50555f0a54c3a5e"),
        ("سپهر صادرات", "614f7f9ea50555f0a54c3a76"),
    ],
    9: [
        ("فرشته شمالی", "61628bcd21718aef96b7bc70"),
        ("فرشته جنوبی", "61628bd821718aef96b7bc8a"),
    ],
    10: [
        ("مرزداران", "614f7f7ca50555f0a54c3a2e"),
        ("ولیعصر ۲", "61628c5621718aef96b7bd0c"),
    ],
    11: [
        ("باغمیشه", "614f7faba50555f0a54c3a8e"),
        ("الهیه", "614f7fc7a50555f0a54c3ad6"),
        ("ولی امر", "6150745aa50555f0a54c4a9a"),
    ],
}

AREA_GROUP_LABELS = {gid: f"گروه {to_fa(gid)}" for gid in AREAS_GROUPS}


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
    return " - ".join(name for name, _ in AREAS_GROUPS.get(gid, []))


def area_ids_for_groups(group_ids) -> list[str]:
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
    return area_ids_for_groups(sorted(AREAS_GROUPS))


def group_short_name(gid: int) -> str:
    items = AREAS_GROUPS.get(gid, [])
    return " - ".join(n for n, _ in items)


def group_short_name_with_number(gid: int) -> str:
    return f"{to_fa(gid)}: {group_short_name(gid)}"


# ============================================================
#  متن‌های منو — کوتاه
# ============================================================

def build_groups_menu_text(state) -> str:
    """
    متن صفحه‌ی انتخاب گزینه‌ها — کوتاه.
    اسم مناطق در دکمه‌ها نمایش داده می‌شود، نه در متن.
    """
    count = len(state.area_groups_selected)
    lines = [
        "📍 *مناطق تبریز*",
        DIV,
        "روی هر گزینه بزن تا انتخاب/حذف شود.",
        "می‌توانی چند گزینه را انتخاب کنی.",
        DIV,
        f"_(تا الان {to_fa(count)} گزینه انتخاب شده)_",
    ]
    return "\n".join(lines)


def build_areas_menu_text(state) -> str:
    """متن صفحه‌ی انتخاب مناطق — کوتاه."""
    selected = len(state.area_ids)
    lines = [
        "📍 *مناطق انتخاب‌شده*",
        DIV,
        "روی هر منطقه بزن تا انتخاب/حذف شود.",
        "بعد «✅ تایید مناطق» را بزن.",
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
