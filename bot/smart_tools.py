"""Customer-facing tools that are implemented and enabled for this bot.

Register future implemented customer tools here; a feature flag alone never
exposes an unfinished feature in the Bale menu.
"""
from __future__ import annotations

from dataclasses import dataclass

from core.feature_flags import enabled_for_bot


@dataclass(frozen=True)
class CustomerTool:
    feature_key: str
    title: str


IMPLEMENTED_CUSTOMER_TOOLS = (
    CustomerTool("property_comparison", "⚖️ مقایسه دو ملک"),
    CustomerTool("property_pdf", "📄 کاتالوگ PDF"),
)

# Temporary product-visibility switch. Keep feature flags, code and data intact;
# the reply menu, direct legacy text and old callbacks all consult this gate.
SMART_TOOLS_MENU_VISIBLE = False


def smart_tools_visible() -> bool:
    return SMART_TOOLS_MENU_VISIBLE


def available_customer_tools(bot_id: str) -> tuple[CustomerTool, ...]:
    if not smart_tools_visible():
        return ()
    return tuple(tool for tool in IMPLEMENTED_CUSTOMER_TOOLS
                 if enabled_for_bot(bot_id, tool.feature_key))
