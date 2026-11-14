# bot/areas.py
"""
گروه‌های مناطق + ساخت متن صفحه‌ی انتخاب.
"""

from .constants import DIV, WIZARD_TOTAL
from .money import to_fa
from .texts import txt, TEXTS

AREAS_GROUPS = {
    1: [("ولیعصر", "614f7fb1a50555f0a54c3aa6"), ("الهی‌پرست", "614f7e4ca50555f0a54c39f3"),
        ("فردوس", "614f7cfea50555f0a54c38f4"), ("ایل‌گلی", "614f7dc5a50555f0a54c395c"),
        ("۳۵ متری سینا", "6172e7cb664468c3a5fc2684"), ("رشدیه", "614f7fbfa50555f0a54c3abe")],
    2: [("گلشهر", "614f7d20a50555f0a54c390c"), ("پرواز", "614f7d2ca50555f0a54c3924"),
        ("رجایی‌شهر", "614f7e06a50555f0a54c39a4"), ("سهند (ایل‌گلی)", "614f7e2aa50555f0a54c39d4")],
    3: [("ویلاشهر", "614f7e0ea50555f0a54c39bc"), ("میرداماد", "614f7dffa50555f0a54c398c"),
        ("یاغچیان", "614f7ceca50555f0a54c38c4")],
    4: [("باغچه‌بان", "614f7cf7a50555f0a54c38dc"), ("زعفرانیه", "614ed19700cace6eac4f9df4"),
        ("ولیعصر جنوبی", "614f7dd3a50555f0a54c3974"), ("توانیر", "614f7fd8a50555f0a54c3aee"),
        ("گلکار", "61628c0921718aef96b7bca4")],
    5: [("خاوران", "614f7eb2a50555f0a54c3a14"), ("نصر", "614f7f81a50555f0a54c3a46"),
        ("سپهر صادرات", "614f7f9ea50555f0a54c3a76"), ("استانداری", "614f7f88a50555f0a54c3a5e")],
    6: [("فرشته شمالی", "61628bcd21718aef96b7bc70"), ("فرشته جنوبی", "61628bd821718aef96b7bc8a"),
        ("مرزداران", "614f7f7ca50555f0a54c3a2e"), ("ولیعصر ۲", "61628c5621718aef96b7bd0c")],
    7: [("باغمیشه", "614f7faba50555f0a54c3a8e"), ("الهیه", "614f7fc7a50555f0a54c3ad6"),
        ("ولی‌امر", "6150745aa50555f0a54c4a9a")],
}

ALL_AREAS: dict[str, dict] = {}
for _gid, _items in AREAS_GROUPS.items():
    for _name, _aid in _items:
        ALL_AREAS[_aid] = {"_id": _aid, "name": _name, "group": _gid}

AREA_NAMES_MAP = {aid: a["name"] for aid, a in ALL_AREAS.items()}


def area_name(aid: str) -> str:
    return AREA_NAMES_MAP.get(aid, aid)


def build_groups_menu_text(state) -> str:
    from .formatting import progress_text
    lines = [
        progress_text(4, WIZARD_TOTAL),
        DIV,
        txt("search_areas_groups"),
        "",
        txt("search_areas_groups_hint"),
        "",
    ]
    try:
        per_line = int(TEXTS.get("search_areas_per_line", "0"))
    except (ValueError, TypeError):
        per_line = 0

    for gid in sorted(AREAS_GROUPS.keys()):
        items = AREAS_GROUPS[gid]
        names = [n for n, _ in items]
        selected_mark = "✅" if gid in state.area_groups_selected else "▫️"
        lines.append(txt("search_group_label", gid=to_fa(gid), mark=selected_mark))
        if per_line == 0:
            lines.append(" • ".join(names))
        else:
            for i in range(0, len(names), per_line):
                lines.append(" • ".join(names[i:i+per_line]))
        lines.append("")
    lines.append(txt("search_groups_count", n=to_fa(len(state.area_groups_selected))))
    return "\n".join(lines)


def build_areas_menu_text(state) -> str:
    from .formatting import progress_text
    group_txt = "، ".join(f"گروه {to_fa(g)}" for g in state.area_groups_selected) or "—"
    lines = [
        progress_text(4, WIZARD_TOTAL),
        DIV,
        txt("search_areas_title", groups=group_txt),
        "",
        txt("search_areas_hint"),
        "",
    ]
    try:
        per_line = int(TEXTS.get("search_areas_per_line", "2"))
    except (ValueError, TypeError):
        per_line = 2

    for gid in state.area_groups_selected:
        items = AREAS_GROUPS.get(gid, [])
        names = [n for n, _ in items]
        lines.append(f"📍 *منطقه‌های گروه {to_fa(gid)}*")
        if per_line == 0:
            lines.append(" • ".join(names))
        else:
            for i in range(0, len(names), per_line):
                lines.append(" • ".join(names[i:i+per_line]))
        lines.append("")
    if state.area_ids:
        selected_names = [area_name(aid) for aid in state.area_ids]
        lines.append(txt("search_areas_selected_title", n=to_fa(len(state.area_ids))))
        lines.append("، ".join(selected_names))
    else:
        lines.append(txt("search_areas_selected_none"))
    return "\n".join(lines)