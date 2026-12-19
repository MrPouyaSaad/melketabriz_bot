"""Conversation-state input locking (Phase: Conversation State Management).

The scripted flow machine (``ai_chat.core.ai_chat_flow.transition``) remains the single
source of truth. These tests pin the additive input-mode layer on top of it:
- free-text steps (budget/specs/timing) stay free;
- action-only steps (route/motivation/type/area/results/complete) only accept
  presented button labels (✓-prefixed region toggles and dynamic pyramid
  «مشاهده … پیشنهاد» labels included);
- unknown/None steps never lock the composer by accident.
"""
import unittest

from ai_chat.core.ai_chat_flow import (
    INPUT_MODE_ACTION_ONLY, INPUT_MODE_FREE, input_mode_for_step,
    text_allowed_for_action, transition,
)


def _state(step):
    return {"current_step": step, "collected_answers": {}, "search_filters": {},
            "selected_path": "buy", "revision": 0, "last_input_id": None,
            "area_selection": [], "area_category": None}


class TestInputMode(unittest.TestCase):
    def test_free_steps(self):
        for step in ("budget", "rent_budget", "sell_price", "owner_price",
                     "features", "rent_specs", "sell_specs", "owner_specs", "sell_area",
                     "timing", "rent_timing", "sell_timing", "owner_timing"):
            self.assertEqual(input_mode_for_step(step), INPUT_MODE_FREE, step)

    def test_action_only_steps(self):
        for step in ("route", "motivation", "property_type", "sell_type",
                     "owner_rent", "area", "owner_area",
                     "results", "complete"):
            self.assertEqual(input_mode_for_step(step), INPUT_MODE_ACTION_ONLY, step)

    def test_unknown_and_none_steps_are_free(self):
        self.assertEqual(input_mode_for_step(None), INPUT_MODE_FREE)
        self.assertEqual(input_mode_for_step("some_future_step"), INPUT_MODE_FREE)


class TestTextAllowedForAction(unittest.TestCase):
    def test_route_step_only_route_labels(self):
        state = _state("route")
        self.assertTrue(text_allowed_for_action("می‌خوام خرید انجام بدم", state))
        self.assertTrue(text_allowed_for_action("می‌خوام اجاره کنم", state))
        self.assertFalse(text_allowed_for_action("یه آپارتمان خوب می‌خوام", state))

    def test_budget_step_accepts_typed_money(self):
        state = _state("budget")
        self.assertTrue(text_allowed_for_action("حدود ۱۰ میلیارد تومان", state))
        self.assertTrue(text_allowed_for_action("هنوز مشخص نیست", state))

    def test_area_step_selector_labels(self):
        state = _state("area")
        self.assertTrue(text_allowed_for_action("مناطق ممتاز", state))
        self.assertTrue(text_allowed_for_action("✓ ولیعصر", state))
        self.assertTrue(text_allowed_for_action("تأیید مناطق", state))
        self.assertTrue(text_allowed_for_action("بدون محدودیت منطقه", state))
        self.assertFalse(text_allowed_for_action("یه منطقه خوب پیشنهاد بده", state))

    def test_results_step_pyramid_labels(self):
        state = _state("results")
        self.assertTrue(text_allowed_for_action("جست‌وجوی فایل‌ها", state))
        self.assertTrue(text_allowed_for_action("مشاهده ۲ پیشنهاد دقیق‌تر", state))
        self.assertTrue(text_allowed_for_action("مشاهده پیشنهاد نهایی", state))
        self.assertTrue(text_allowed_for_action("تغییر فیلترها", state))
        self.assertTrue(text_allowed_for_action("بررسی فایل‌ها برای بازدید", state))
        self.assertFalse(text_allowed_for_action("یه خونه دیگه نشونم بده", state))

    def test_complete_step_advisor_button_removed(self):
        # The «درخواست راهنمایی مشاور» section is gone: no button, no free text.
        from ai_chat.core.ai_chat_flow import allowed_action_labels
        state = _state("complete")
        self.assertNotIn("درخواست راهنمایی مشاور", allowed_action_labels(state))
        self.assertFalse(text_allowed_for_action("درخواست راهنمایی مشاور", state))
        self.assertFalse(text_allowed_for_action("ممنون، خداحافظ", state))

    def test_sell_area_accepts_typed_address(self):
        state = _state("sell_area")
        self.assertEqual(input_mode_for_step("sell_area"), INPUT_MODE_FREE)
        self.assertTrue(text_allowed_for_action("رشدیه، خیابان لاله، کوچه ۵", state))
        # Region categories are gone: no region-selector option survives at sell_area.
        from ai_chat.core.ai_chat_flow import allowed_action_labels
        labels = allowed_action_labels(state)
        self.assertNotIn("مناطق ممتاز", labels)
        self.assertNotIn("تأیید مناطق", labels)

    def test_property_type_step_exact_labels(self):
        state = _state("property_type")
        self.assertTrue(text_allowed_for_action("آپارتمان", state))
        self.assertFalse(text_allowed_for_action("یه چیز خوب", state))


class TestTransitionUnchanged(unittest.TestCase):
    """The additive layer must not alter the underlying machine."""

    def test_invalid_free_text_at_action_step_still_reprompts(self):
        state = _state("route")
        _next, result = transition(state, "متن آزاد بی‌ربط", input_id="t1")
        self.assertIn("buttons", result)
        self.assertEqual(_next["current_step"], "route")

    def test_typed_budget_still_advances(self):
        state = _state("budget")
        _next, result = transition(state, "۱۰ میلیارد تومان", input_id="t2")
        self.assertNotIn("duplicate", result)
        self.assertEqual(_next["current_step"], "area")


if __name__ == "__main__":
    unittest.main()
