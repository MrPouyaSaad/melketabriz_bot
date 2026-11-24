# bot/state.py
"""
UserState و نگه‌داری وضعیت کاربران.
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class UserState:
    # ========== جستجو (wizard) ==========
    trade: Optional[str] = None
    ptype: Optional[str] = None
    space_min: Optional[int] = None
    space_max: Optional[int] = None
    price_min: Optional[int] = None
    price_max: Optional[int] = None
    floor_min: Optional[int] = None
    floor_max: Optional[int] = None
    rooms_min: Optional[int] = None
    rooms_max: Optional[int] = None
    total_floors_min: Optional[int] = None
    total_floors_max: Optional[int] = None
    units_min: Optional[int] = None
    units_max: Optional[int] = None
    construct_types: list = field(default_factory=list)
    deed_types: list = field(default_factory=list)
    elevator: Optional[bool] = None
    parking: Optional[bool] = None
    warehouse: Optional[bool] = None
    installation: Optional[bool] = None
    luxury: Optional[bool] = None
    ocasion: Optional[bool] = None
    urgent: Optional[bool] = None
    step: str = "idle"

    # ========== مناطق ==========
    area_ids: list = field(default_factory=list)
    area_groups_selected: list = field(default_factory=list)
    area_all_selected: bool = False
    area_step: str = "idle"

    # ========== ثبت فروش ==========
    sale_ptype: Optional[str] = None
    sale_region: Optional[str] = None
    sale_area: Optional[str] = None
    sale_rooms: Optional[str] = None
    sale_floor: Optional[str] = None
    sale_year: Optional[str] = None
    sale_parking: Optional[str] = None
    sale_elevator: Optional[str] = None
    sale_price: Optional[str] = None
    sale_price_value: Optional[int] = None
    sale_phone: Optional[str] = None
    sale_step: str = "idle"

    # ========== مشاوره (استفاده نمی‌شود) ==========
    cs_step: str = "idle"
    profile: dict = field(default_factory=dict)
    cs_pool: list = field(default_factory=list)
    cs_seen: set = field(default_factory=set)
    cs_count: int = 0
    probe_step: str = "idle"
    probe_budget: Optional[int] = None

    # ========== کد ==========
    code_step: str = "idle"
    code_prop: dict = field(default_factory=dict)

    # ========== استوری ==========
    story_step: str = "idle"

    # ========== ابزارهای هوشمند / مقایسه دو ملک ==========
    comparison_step: str = "idle"
    comparison_first: object = None
    comparison_second: object = None
    catalog_step: str = "idle"
    catalog_draft_id: str = ""
    catalog_codes: list = field(default_factory=list)

    # ========== بازدید ==========
    visit_step: str = "idle"
    visit_prop: dict = field(default_factory=dict)
    visit_name: str = ""
    visit_phone: str = ""
    visit_note: str = ""
    visit_candidates: list = field(default_factory=list)
    visit_selected_codes: list = field(default_factory=list)
    visit_selected_props: dict = field(default_factory=dict)
    visit_quick_mode: bool = False
    visit_session_props: list = field(default_factory=list)
    visit_multi_msg_id: int = 0

    # ========== Handoff ==========
    handoff_step: str = "idle"
    handoff_action: str = ""
    handoff_free_name: str = ""
    handoff_free_phone: str = ""
    focus_code: Optional[str] = None

    # ========== ادمین: پاسخ به lead ==========
    lead_reply_to: Optional[int] = None
    lead_reply_step: str = "idle"   # idle / waiting_text

    # ========== کاربر ==========
    name: str = ""
    phone: str = ""
    shown: dict = field(default_factory=dict)
    liked: dict = field(default_factory=dict)
    disliked: set = field(default_factory=set)
    prefs: dict = field(default_factory=dict)

    # ========== ارسال ==========
    send_cancel: bool = False
    send_active: bool = False
    send_page: int = 1
    send_buffer: list = None
    send_sent: int = 0
    send_failed: int = 0
    send_total: int = 0
    send_filters: dict = None
    send_source_unavailable: bool = False
    send_task: object = None
    send_link_has_more: bool = False
    send_link_seen_codes: set = field(default_factory=set)
    send_link_max_page: int = 1000
    send_link_loading: bool = False

    # ========== لینک جستجوی اشتراکی ==========
    share_link: dict | None = None
    user_id: str = ""
    current_update_key: str = ""

    # ========== _KEEP ==========
    _SEND_FIELDS = (
        "send_cancel", "send_active", "send_page", "send_buffer",
        "send_sent", "send_failed", "send_total", "send_filters",
        "send_source_unavailable", "send_task",
        "send_link_has_more", "send_link_seen_codes", "send_link_max_page",
        "send_link_loading",
    )
    _KEEP = _SEND_FIELDS + (
        "name", "phone", "shown", "liked", "disliked", "prefs",
        "visit_session_props",
        "visit_name",
        "visit_phone",
    )

    def reset_forms(self):
        fresh = UserState()
        for k, v in fresh.__dict__.items():
            if k not in self._KEEP:
                setattr(self, k, v)

    def clear_send(self):
        fresh = UserState()
        for k in self._SEND_FIELDS:
            setattr(self, k, getattr(fresh, k))


user_state: dict[int, UserState] = {}


def get_state(user_id: int) -> UserState:
    return user_state.setdefault(user_id, UserState())


def is_rental(state: UserState) -> bool:
    return state.trade == "رهن و اجاره"


def display_name(state: UserState) -> str:
    return f" {state.name}" if state.name else ""


def remember_property(state: UserState, prop: dict):
    code = prop.get("code")
    if not code:
        return
    state.shown[code] = prop
    if len(state.shown) > 150:
        for k in list(state.shown):
            if k not in state.liked:
                state.shown.pop(k, None)
                break
