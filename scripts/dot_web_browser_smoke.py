"""Playwright acceptance for synthetic browser operations. No traces or secrets are persisted."""
import json
import re
import sys
import time

from playwright.sync_api import expect, sync_playwright


STAGING = "https://dot-staging.advisor24.ir/dot-console"


def login(page, base, credentials):
    page.goto(base, wait_until="domcontentloaded")
    form = page.locator("#login")
    form.locator('[name="username"]').fill(credentials["username"])
    form.locator('[name="password"]').fill(credentials["password"])
    with page.expect_response(lambda response: response.url == base + "/login") as pending:
        form.locator("button").click()
    assert pending.value.status == 200, f"Browser login failed: HTTP {pending.value.status}"


def flow(ceo, filing, customer, base, filing_manager, customer_manager):
    def assign(reference, manager, title, customer_id=None):
        ceo.goto(base + "/ceo")
        existing = ceo.get_by_role("link", name=reference, exact=True)
        if existing.count():
            existing.click()
        else:
            ceo.locator('[name="manager"]').select_option(label=manager)
            ceo.get_by_label("Mission reference").fill(reference)
            ceo.get_by_label("Title", exact=True).fill(title)
            ceo.get_by_label("Instructions").fill("Synthetic browser acceptance performed by the test operator, not Dot.")
            if customer_id:
                ceo.locator('[name="customer"]').select_option(customer_id)
            ceo.get_by_role("button", name="Assign mission").click()
            expect(ceo.get_by_role("status")).to_contain_text("Saved")
        return re.search(r"mission_id=([a-f0-9]{32})", ceo.url)[1]

    filing_id = assign("MT-BG-FILING-01", filing_manager, "Synthetic browser filing acceptance")
    customer_id = assign("MT-BG-CUSTOMER-01", customer_manager, "Synthetic browser visit acceptance", "STG-C003")
    filing_url = base + "/filing?mission_id=" + filing_id
    filing.goto(filing_url)
    expect(filing.get_by_text("36 matching properties.")).to_be_visible()
    filing.get_by_role("link", name="Next page").click()
    filing.get_by_role("link", name="STG-P036", exact=True).click()
    expect(filing.get_by_role("heading", name="STG-P036 details")).to_be_visible()
    filing.goto(filing_url)
    filing.get_by_label("Feature").select_option("parking")
    filing.get_by_role("button", name="Search properties").click()
    expect(filing.get_by_text("12 matching properties.")).to_be_visible()
    filing.goto(filing_url)
    if filing.get_by_role("button", name="Start mission").count():
        filing.get_by_role("button", name="Start mission").click()
    if filing.get_by_role("button", name="Submit report to CEO").count():
        filing.get_by_label("Report summary").fill("Synthetic ranking entered by the browser test operator.")
        for i in range(10):
            filing.locator('[name="property_id"]').nth(i).select_option(f"STG-P{i+1:03}")
            filing.locator('[name="score"]').nth(i).fill(str(90 - i))
            filing.locator('[name="reason"]').nth(i).fill("Synthetic acceptance evidence.")
            filing.locator('[name="weakness"]').nth(i).fill("Synthetic; verify independently.")
        filing.get_by_role("button", name="Submit report to CEO").click()
        expect(filing.get_by_role("status")).to_contain_text("Saved")

    denied = customer.goto(base + "/customer-relations?mission_id=" + filing_id)
    assert denied.status == 404, f"Cross-unit mission: HTTP {denied.status}"
    customer.goto(base + "/customer-relations?mission_id=" + customer_id)
    expect(customer.get_by_text("I am ready and consent", exact=False)).to_be_visible()
    if customer.get_by_role("button", name="Start mission").count():
        customer.get_by_role("button", name="Start mission").click()
    if customer.get_by_role("button", name="Record reply").count() and not customer.get_by_text(
            "Central inbox visit:", exact=False).count():
        if not customer.get_by_label("Visit date").count():
            customer.get_by_label("Reply to synthetic customer").fill(
                "Synthetic reply entered by the browser test operator.")
            customer.get_by_role("button", name="Record reply").click()
        customer.get_by_label("Visit date").fill("2099-01-10")
        customer.get_by_label("Visit time").fill("14:30")
        customer.get_by_label("Confirm the synthetic customer's consent and readiness").check()
        customer.get_by_role("button", name="Register synthetic visit").click()
        expect(customer.get_by_role("status")).to_contain_text("Saved")
    match = re.search(r"Central inbox visit: ([a-f0-9]{32})", customer.locator("main").inner_text())
    assert match, "Missing central visit ID in the browser."
    expect(customer.get_by_text("external delivery disabled", exact=False).first).to_be_visible()
    if customer.get_by_role("button", name="Submit report to CEO").count():
        customer.get_by_label("Report summary").fill("Synthetic visit registered without external delivery.")
        customer.get_by_role("button", name="Submit report to CEO").click()

    ceo.goto(base + "/ceo?mission_id=" + filing_id)
    report = re.search(r"Report #(\d+)", ceo.locator("main").inner_text())
    assert report, "Filing report not visible to CEO."
    ceo.goto(base + "/ceo?mission_id=" + customer_id)
    expect(ceo.get_by_text("Synthetic visit registered without external delivery.", exact=True)).to_be_visible()
    return {"filing_mission": filing_id, "filing_report": report[1],
            "customer_mission": customer_id, "central_visit": match[1]}


def run_browser(callback):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            return callback(browser)
        finally:
            browser.close()


def staging(browser, credentials):
    pages = [browser.new_context().new_page() for _ in range(3)]
    last_request = 0.0

    def pace(route):
        nonlocal last_request
        # All three test contexts share an IP and the staging vhost's 60/minute limit.
        delay = 1.15 - (time.monotonic() - last_request)
        if delay > 0:
            time.sleep(delay)
        last_request = time.monotonic()
        route.continue_()

    for role, page in zip(("ceo", "filing", "customer"), pages):
        page.route("**/dot-console/**", pace)
        try:
            login(page, STAGING, credentials[role])
        except Exception:
            raise RuntimeError(f"Browser login failed for {role}; credential values withheld.") from None
    return flow(*pages, STAGING, credentials["filing"]["manager_label"], credentials["customer"]["manager_label"])


if __name__ == "__main__":
    supplied = json.load(sys.stdin)
    print(json.dumps(run_browser(lambda browser: staging(browser, supplied))))
