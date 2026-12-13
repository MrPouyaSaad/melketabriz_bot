"""Customer Journey Audit & Fix Verification for Advisor24 AI Chat — 3 personas via Playwright.

Runs against the live dev server at http://127.0.0.1:8000/ai-chat.
ASCII-only identifiers to avoid console encoding issues.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List
from playwright.sync_api import sync_playwright, Page, TimeoutError as PWTimeout

BASE_URL = "http://127.0.0.1:8000/ai-chat"

TEST_MOBILES = {
    "p1": "09121234567",
    "p2": "09122345678",
    "p3": "09123456789",
}


@dataclass
class Persona:
    key: str
    name: str
    mobile: str
    scenario: str
    stage: str = "entry"
    cards_seen: int = 0
    clicks: int = 0
    visit_requested: bool = False
    errors: List[str] = field(default_factory=list)
    findings: List[str] = field(default_factory=list)


PERSONAS = [
    Persona(
        key="p1",
        name="customer_regular",
        mobile=TEST_MOBILES["p1"],
        scenario="apartment in Valiasr, 1.5B toman, 100-130 sqm, parking + elevator",
    ),
    Persona(
        key="p2",
        name="customer_hesitant",
        mobile=TEST_MOBILES["p2"],
        scenario="800M toman, no specific area, needs guidance",
    ),
    Persona(
        key="p3",
        name="customer_specific",
        mobile=TEST_MOBILES["p3"],
        scenario="apartment in Rushdieh or Baghmisheh, 2B toman, 3+ bedrooms",
    ),
]


def fill_contact(page: Page, persona: Persona) -> None:
    page.wait_for_selector("#contact-name", state="visible", timeout=10000)
    page.fill("#contact-name", persona.name)
    page.fill("#contact-mobile", persona.mobile)
    page.click("#contact-form button[type='submit']")
    page.wait_for_selector("#contact-dialog", state="hidden", timeout=10000)
    page.wait_for_timeout(1500)


def wait_for_new_assistant(page: Page, before_count: int) -> None:
    page.wait_for_function(
        f"() => document.querySelectorAll('#messages .message.assistant').length > {before_count}",
        timeout=45000,
    )
    page.wait_for_function(
        "() => !document.getElementById('send').disabled",
        timeout=30000,
    )


def count_cards(page: Page) -> int:
    return page.locator(".property-card").count()


def click_flow_choice(page: Page, label_substring: str) -> bool:
    """Click a flow-choice button whose label contains the given substring."""
    buttons = page.locator(".flow-choice")
    count = buttons.count()
    for i in range(count):
        btn = buttons.nth(i)
        try:
            label = btn.locator(".flow-choice-label").text_content()
        except PWTimeout:
            continue
        if label_substring in label:
            visible = btn.is_visible()
            is_disabled = btn.get_attribute("disabled") is not None
            if visible and not is_disabled:
                btn.click()
                return True
    return False


def run_audit() -> List[Persona]:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        for persona in PERSONAS:
            print(f"\n{'='*60}")
            print(f"Persona: {persona.name} ({persona.key})")
            print(f"{'='*60}")
            print(f"Scenario: {persona.scenario}")

            context = browser.new_context(viewport={"width": 1280, "height": 900})
            page = context.new_page()

            try:
                # --- Stage A: Entry ---
                page.goto(BASE_URL, wait_until="domcontentloaded")
                try:
                    page.wait_for_selector("#contact-name, #welcome", state="visible", timeout=15000)
                except PWTimeout:
                    body = page.locator("body").inner_html()
                    persona.errors.append(f"Page load failed. Body len={len(body)}")
                    print(f"  [A] Entry — page load failed")
                    context.close()
                    continue

                theme = page.evaluate("() => document.documentElement.dataset.theme")
                persona.findings.append(f"Entry: page loaded, theme={theme}")
                print(f"  [A] Entry — theme={theme}")

                title = page.locator("header strong").text_content()
                persona.findings.append(f"Identity: {title}")
                print(f"  Identity: {title}")

                # --- Stage B: Contact ---
                contact_shown = (
                    page.locator("#contact-dialog").count() > 0
                    and page.locator("#contact-name").is_visible()
                )
                if contact_shown:
                    try:
                        fill_contact(page, persona)
                        persona.findings.append("Contact: submitted successfully")
                        print("  [B] Contact — submitted")
                    except PWTimeout as exc:
                        persona.errors.append(f"Contact submission failed: {exc}")
                        print(f"  [B] Contact — failed: {exc}")
                        context.close()
                        continue
                    persona.clicks += 1
                else:
                    first_sugg = page.locator("[data-prompt]").first
                    if first_sugg.count() > 0 and first_sugg.is_visible():
                        first_sugg.click()
                        persona.clicks += 1
                        page.wait_for_timeout(1000)

                # Check state after contact
                input_dis = page.evaluate("() => document.getElementById('prompt').disabled")
                send_dis = page.evaluate("() => document.getElementById('send').disabled")
                welcome_vis = page.locator("#welcome").is_visible()
                fc_count = page.locator(".flow-choice").count()
                msg_count = page.evaluate("() => document.querySelectorAll('#messages .message.assistant').length")
                persona.findings.append(f"After contact: welcome={welcome_vis}, input_disabled={input_dis}, send_disabled={send_dis}, flow_choice_buttons={fc_count}, assistant_msgs={msg_count}")
                print(f"  [Debug] welcome={welcome_vis}, input_disabled={input_dis}, send_disabled={send_dis}, flow_choice={fc_count}, assistant_msgs={msg_count}")

                # --- Stage C-D: Conversation ---
                # Welcome message already rendered with flow-choice buttons (route selection)
                # Scripted flow: action_only at "route" step, input locked, buttons enabled
                fc_count = page.locator(".flow-choice").count()
                persona.findings.append(f"Flow choice buttons available: {fc_count}")
                print(f"  [C-D] Flow choice buttons: {fc_count}")

                # Click flow choice button (route: buy for p1/p3, first available for p2)
                clicked = False
                if persona.key in ("p1", "p3"):
                    clicked = click_flow_choice(page, "خرید انجام بدم")
                if not clicked:
                    buttons = page.locator(".flow-choice")
                    if buttons.count() > 0:
                        btn = buttons.first
                        visible = btn.is_visible()
                        is_disabled = btn.get_attribute("disabled") is not None
                        if visible and not is_disabled:
                            btn.click()
                            clicked = True

                if clicked:
                    persona.clicks += 1
                    persona.findings.append("Flow choice button clicked")
                    print("  [C-D] Flow choice clicked")
                    try:
                        before = page.evaluate("() => document.querySelectorAll('#messages .message.assistant').length")
                        wait_for_new_assistant(page, before)
                    except PWTimeout:
                        persona.errors.append("No assistant response after flow choice")
                        print("  [C-D] No assistant response (timeout)")
                        context.close()
                        continue
                else:
                    persona.errors.append("No clickable flow choice button found")
                    print("  [C-D] No clickable flow choice button")
                    context.close()
                    continue

                # Count cards
                cards = count_cards(page)
                persona.cards_seen = cards
                persona.findings.append(f"Property cards: {cards}")
                print(f"  [C-D] Cards: {cards}")

                if cards > 0:
                    card_el = page.locator(".property-card").first
                    title_el = card_el.locator(".property-card-title, h3").first
                    if title_el.count() > 0:
                        ctitle = title_el.text_content()
                        persona.findings.append(f"First card: {ctitle}")
                        print(f"  First card: {ctitle}")

                # --- Stage E: Gallery / Visit ---
                visit_btn = page.locator("#gallery-visit")
                if cards > 0 and visit_btn.count() > 0:
                    card_el = page.locator(".property-card").first
                    card_el.click()
                    persona.clicks += 1
                    try:
                        page.wait_for_selector("#property-lightbox", state="visible", timeout=10000)
                    except PWTimeout:
                        persona.errors.append("Lightbox did not open")
                        print("  [E] Lightbox did not open")
                    else:
                        persona.findings.append("Lightbox opened")
                        print("  [E] Lightbox opened")

                        imgs = page.locator("#property-lightbox-track img").count()
                        persona.findings.append(f"Gallery images: {imgs}")
                        print(f"  Gallery images: {imgs}")

                        try:
                            vdis = visit_btn.get_attribute("disabled")
                            if vdis is None:
                                visit_btn.click()
                                persona.clicks += 1
                                page.wait_for_timeout(2000)
                                persona.visit_requested = True
                                persona.findings.append("Visit button clicked")
                                print("  [G] Visit button clicked")
                            else:
                                persona.errors.append("Visit button is disabled")
                                print("  [G] Visit button disabled")
                        except PWTimeout as exc:
                            persona.errors.append(f"Visit button click failed: {exc}")
                            print(f"  [G] Visit button failed: {exc}")

                        page.keyboard.press("Escape")
                        try:
                            page.wait_for_selector("#property-lightbox", state="hidden", timeout=10000)
                        except PWTimeout:
                            pass

                # --- Stage F: Follow-up ---
                page.wait_for_timeout(2000)
                final_cards = count_cards(page)
                persona.findings.append(f"Cards after follow-up: {final_cards}")
                print(f"  [F] Cards after follow-up: {final_cards}")

                persona.stage = "completed"

            except Exception as exc:
                persona.errors.append(f"Unexpected error: {type(exc).__name__}: {exc}")
                print(f"  Unexpected error: {exc}")
            finally:
                context.close()

        browser.close()

    return PERSONAS


if __name__ == "__main__":
    results = run_audit()
    print("\n" + "=" * 60)
    print("AUDIT SUMMARY")
    print("=" * 60)
    for p in results:
        print(f"\n{p.name} ({p.key}):")
        print(f"  Stage: {p.stage}")
        print(f"  Cards seen: {p.cards_seen}")
        print(f"  Clicks: {p.clicks}")
        print(f"  Visit requested: {'YES' if p.visit_requested else 'NO'}")
        if p.errors:
            print(f"  Errors: {p.errors}")
        for f in p.findings:
            print(f"  - {f}")
