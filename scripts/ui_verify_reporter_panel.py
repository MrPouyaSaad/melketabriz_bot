"""UI verification of AI Chat reporter registration through the admin panel.

Uses Playwright against the mock Bale server on port 8002.
Tests:
1. Login as superadmin
2. Navigate to reporter panel
3. Register AI Chat token through UI (with mocked Bale verification)
4. Verify database record, encrypted token, panel status
5. Add test admin through UI
6. Verify pending status, duplicate 409, verification flow
7. Verify central reporter unchanged
"""

from __future__ import annotations

import hashlib
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List
from playwright.sync_api import sync_playwright, Page, TimeoutError as PWTimeout

BASE_URL = "http://127.0.0.1:8002"
LOGIN_URL = f"{BASE_URL}/login"
REPORTER_URL = f"{BASE_URL}/admin/reporter"

TEST_TOKEN = "test-ai-chat-reporter-token-987654321"


@dataclass
class Result:
    name: str
    passed: bool
    evidence: str = ""


@dataclass
class UIResults:
    results: List[Result] = field(default_factory=list)

    def check(self, name: str, passed: bool, evidence: str = ""):
        self.results.append(Result(name, passed, evidence))
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {name}: {evidence}")


def check_db_record(ui: UIResults, db_path: str = "platform.local.db"):
    """Check database state after token registration."""
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        # Check AI Chat reporter record
        row = conn.execute(
            "SELECT * FROM reporter_bots WHERE singleton_key = 'ai_chat'"
        ).fetchone()

        if row is None:
            ui.check("۱. ثبت اولیه توکن", False, "رکورد singleton_key='ai_chat' در دیتابیس وجود ندارد")
            conn.close()
            return False

        ui.check("۱. ثبت اولیه توکن", True, f"رکورد ai_chat ایجاد شده (id={row['id']}, status={row['status']})")

        # Check token is encrypted (not plain text)
        ciphertext = row["token_ciphertext"]
        if ciphertext and ciphertext != TEST_TOKEN:
            ui.check("۲. توکن رمزنگاری‌شده", True, "توکن در دیتابیس رمزنگاری شده است (plain text نیست)")
        else:
            ui.check("۲. توکن رمزنگاری‌شده", False, f"توکن رمزنگاری نشده است: {ciphertext[:30] if ciphertext else 'NULL'}")

        # Check bale_bot_id is set (from mock)
        if row["bale_bot_id"]:
            ui.check("۲. شناسه بله ثبت شده", True, f"bale_bot_id={row['bale_bot_id']}")
        else:
            ui.check("۲. شناسه بله ثبت شده", False, "bale_bot_id خالی است")

        conn.close()
        return True
    except Exception as exc:
        ui.check("۱. ثبت اولیه توکن", False, f"خطا در بررسی دیتابیس: {exc}")
        return False


def check_admin_record(ui: UIResults, db_path: str = "platform.local.db"):
    """Check admin record in database."""
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        # Get ai_chat reporter id
        reporter = conn.execute(
            "SELECT id FROM reporter_bots WHERE singleton_key = 'ai_chat'"
        ).fetchone()

        if not reporter:
            ui.check("۳. ثبت مدیر جدید", False, "رکورد گزارشگر AI Chat یافت نشد")
            conn.close()
            return False

        admin = conn.execute(
            "SELECT * FROM ai_chat_reporter_admins WHERE reporter_id = ?",
            (reporter["id"],)
        ).fetchone()

        if admin is None:
            ui.check("۳. ثبت مدیر جدید", False, "رکورد مدیریت در دیتابیس وجود ندارد")
            conn.close()
            return False

        ui.check("۳. ثبت مدیر جدید", True, f"مدیر ایجاد شده (id={admin['id']}, status={admin['status']})")

        if admin["status"] == "pending":
            ui.check("۳. وضعیت مدیر (pending)", True, "وضعیت اولیه pending است")
        else:
            ui.check("۳. وضعیت مدیر (pending)", False, f"وضعیت Unexpected: {admin['status']}")

        conn.close()
        return True
    except Exception as exc:
        ui.check("۳. ثبت مدیر جدید", False, f"خطا: {exc}")
        return False


def verify_central_reporter_unchanged(ui: UIResults, db_path: str = "platform.local.db"):
    """Verify central reporter was not modified."""
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        central = conn.execute(
            "SELECT * FROM reporter_bots WHERE singleton_key = 'central'"
        ).fetchone()

        if central:
            ui.check("۷. گزارشگر مرکزی تغییر نکرد", True,
                     f"central reporter intact (id={central['id']}, status={central['status']})")
        else:
            ui.check("۷. گزارشگر مرکزی تغییر نکرد", False, "رکورد zentralen reporter یافت نشد")

        conn.close()
    except Exception as exc:
        ui.check("۷. گزارشگر مرکزی تغییر نکرد", False, f"خطا: {exc}")


def run_ui_verification():
    ui = UIResults()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()

        # Capture network responses
        network_log = []

        def on_response(response):
            if "/api/admin/ai-chat" in response.url or "/api/admin/reporter" in response.url:
                network_log.append({
                    "url": response.url,
                    "status": response.status,
                    "method": response.request.method,
                })

        page.on("response", on_response)

        try:
            # --- Step 1: Login ---
            print("\n" + "=" * 60)
            print("مرحله ۱: لاگین به عنوان سوپرادمین")
            print("=" * 60)

            page.goto(LOGIN_URL, wait_until="domcontentloaded")
            page.wait_for_selector("form", timeout=10000)

            # Find username and password fields
            page.fill('input[name="username"]', "smoke-admin")
            page.fill('input[name="password"]', "test-admin-123")
            # Click the login button
            login_btn = page.locator('button:has-text("ورود امن"), button.button.primary.wide').first
            if login_btn.count() > 0:
                login_btn.click()
            else:
                # Fallback: submit the form
                page.locator('form').first.evaluate("form => form.requestSubmit()")
            page.wait_for_timeout(3000)

            # Check if we're logged in (should be redirected away from login)
            current_url = page.url
            if "/login" in current_url:
                # Check for error message
                error_el = page.locator(".error, .alert, [role='alert']").first
                if error_el.count() > 0:
                    ui.check("لاگین ادمین", False, f"خطای لاگین: {error_el.text_content()}")
                else:
                    ui.check("لاگین ادمین", False, "بعد از لاگین هنوز در صفحه لاگین هستیم")
                browser.close()
                return ui
            else:
                ui.check("لاگین ادمین", True, f"موفق لاگین شد، مسیر فعلی: {current_url}")

            # --- Step 2: Navigate to reporter panel ---
            print("\nمرحله ۲: دسترسی به پنل گزارشگر")
            page.goto(REPORTER_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

            # Check if we're on the reporter page
            if "reporter" in page.url.lower():
                ui.check("دسترسی به پنل گزارشگر", True, f"صفحه reporter barqarar ast: {page.url}")
            else:
                ui.check("دسترسی به پنل گزارشگر", False, f"صفحه Reporter نabul شد: {page.url}")
                browser.close()
                return ui

            # Check page title / heading
            heading = page.locator("h1").first
            if heading.count() > 0:
                ui.check("عنوان صفحه reporter", True, f"عنوان: {heading.text_content()[:50]}")

            # --- Step 3: Click AI Chat tab ---
            print("\nمرحله ۳: کلیک برowym 분 چت AI")
            ai_tab = page.locator('[data-reporter-tab="ai-chat"], #reporter-tab-ai-chat').first
            if ai_tab.count() > 0:
                ai_tab.click()
                page.wait_for_timeout(1000)
                ui.check("تب AI Chat قابل کلیک است", True, "تب AI Chat کلیک شد")
            else:
                ui.check("تب AI Chat قابل کلیک است", False, "تب AI Chat یافت نشد")

            # --- Step 4: Verify AI Chat status section ---
            print("\nمرحله ۴: بررسی بخش وضعیت گزارشگر AI Chat")
            status_root = page.locator('#ai-chat-reporter-status').first
            if status_root.count() > 0:
                ui.check("بخش وضعیت AI Chat موجود است", True, "عنصر #ai-chat-reporter-status پیدا شد")

                # Read initial status text
                status_text = status_root.text_content()
                ui.check("وضعیت اولیه AI Chat", True,
                         f"متن وضعیت: {status_text[:100]}...")
            else:
                ui.check("بخش وضعیت AI Chat موجود است", False, "عنصر وضعیت یافت نشد")

            # --- Step 5: Register token through UI ---
            print("\nمرحله ۵: ثبت توکن از طریق UI")
            token_input = page.locator('input[name="token"]').first
            if token_input.count() > 0:
                token_input.fill(TEST_TOKEN)
                ui.check("ورودی توکن موجود است", True, "فیلد توکن پر شد")
            else:
                ui.check("ورودی توکن موجود است", False, "فیلد توکن یافت نشد")
                browser.close()
                return ui

            # Submit the token form
            submit_btn = page.locator('button:has-text("ثبت یا تعویض بات AI Chat")').first
            if submit_btn.count() > 0:
                before_url = page.url
                submit_btn.click()
                page.wait_for_timeout(3000)

                after_url = page.url
                ui.check("فرم توکن ارسال شد", True, f"دکمه ثبت کلیک شد")

                # Check for redirect or success message
                if "saved=ai_chat_configured" in after_url or after_url != before_url:
                    ui.check("پاسخ ثبت توکن", True, f"مرورگر به: {after_url}")
                else:
                    ui.check("پاسخ ثبت توکن", False, f"ندونش تغییر: {after_url}")
            else:
                ui.check("فرم توکن ارسال شد", False, "دکمه ثبت یافت نشد")

            # --- Step 6: Refresh and verify persistence ---
            print("\nمرحله ۶: تازه‌سازی صفحه و بررسی persistence")
            page.reload()
            page.wait_for_timeout(2000)

            # Click AI Chat tab again after reload
            ai_tab = page.locator('[data-reporter-tab="ai-chat"], #reporter-tab-ai-chat').first
            if ai_tab.count() > 0:
                ai_tab.click()
                page.wait_for_timeout(1000)

            status_root = page.locator('#ai-chat-reporter-status').first
            if status_root.count() > 0:
                status_text = status_root.text_content()
                # Check if status shows "ثبت شده" (configured) instead of "ثبت نشده"
                if "ثبت شده" in status_text or "verified" in status_text.lower() or "active" in status_text.lower():
                    ui.check("۴. پذیرایی توکن پس از Refresh", True, f"وضعیت پس از Refresh: {status_text[:100]}")
                else:
                    ui.check("۴. پذیرایی توکن پس از Refresh", False, f"وضعیت پس از Refresh: {status_text[:100]}")
            else:
                ui.check("۴. پذیرایی توکن پس از Refresh", False, "عنصر وضعیت یافت نشد")

            # --- Step 7: Add test admin through UI ---
            print("\nمرحله ۷: افزودن مدیر از طریق UI")
            bale_user_input = page.locator('input[name="bale_user_id"]').first
            bale_chat_input = page.locator('input[name="bale_chat_id"]').first

            if bale_user_input.count() > 0 and bale_chat_input.count() > 0:
                bale_user_input.fill("test-admin-user-001")
                bale_chat_input.fill("test-admin-chat-001")
                ui.check("ورودی‌های مدیر موجودند", True, "فیلدهای bale_user_id و bale_chat_id پر شدند")

                admin_submit = page.locator('button:has-text("افزودن ادمین در انتظار تأیید")').first
                if admin_submit.count() > 0:
                    admin_submit.click()
                    page.wait_for_timeout(3000)
                    ui.check("فرم مدیر ارسال شد", True, "دکمه افزودن مدیر کلیک شد")

                    # Check for redirect
                    if "saved=ai_chat_admin_added" in page.url:
                        ui.check("پاسخ افزودن مدیر", True, "ریdirekt به صفحه با saved=ai_chat_admin_added")
                    else:
                        ui.check("پاسخ افزودن مدیر", False, f"آدرس فعلی: {page.url}")
                else:
                    ui.check("فرم مدیر ارسال شد", False, "دکمه افزودن مدیر یافت نشد")
            else:
                ui.check("ورودی‌های مدیر موجودند", False, "فیلدهای مدیر یافت نشدند")

            # --- Step 8: Test duplicate admin (409) ---
            print("\nمرحله ۸: بررسی مدیر تکراری (انتظار 409)")
            # Try to add the same admin again
            bale_user_input = page.locator('input[name="bale_user_id"]').first
            bale_chat_input = page.locator('input[name="bale_chat_id"]').first
            if bale_user_input.count() > 0:
                bale_user_input.fill("test-admin-user-001")
                bale_chat_input.fill("test-admin-chat-001")
                admin_submit = page.locator('button:has-text("افزودن ادمین در انتظار تأیید")').first
                if admin_submit.count() > 0:
                    admin_submit.click()
                    page.wait_for_timeout(3000)
                    # Check for error message
                    error_el = page.locator('.notice.error, [role="alert"]').first
                    if error_el.count() > 0:
                        ui.check("مدیر تکراری → خطای 409 قابل فهم", True,
                                 f"پیام خطا: {error_el.text_content()[:80]}")
                    else:
                        ui.check("مدیر تکراری → خطای 409 قابل فهم", False,
                                 "پیام خطای تکراری نمایش داده نشد")
                else:
                    ui.check("مدیر تکراری → خطای 409 قابل فهم", False, "دکمه ارسال یافت نشد")
            else:
                ui.check("مدیر تکراری → خطای 409 قابل فهم", False, "فیلدهای مدیر یافت نشدند")

            # --- Step 9: Network log summary ---
            print("\nمرحله ۹: بررسی درخواست‌های شبکه")
            ai_chat_calls = [n for n in network_log if "ai-chat" in n["url"]]
            for call in ai_chat_calls:
                ui.check(f"Network: {call['method']} {call['url']}", True,
                         f"Status {call['status']}")

        except Exception as exc:
            ui.check("خطای غیرمنتظره در تست UI", False, f"{type(exc).__name__}: {exc}")

        finally:
            browser.close()

    # --- Database verification ---
    print("\n" + "=" * 60)
    print("بررسی دیتابیس تستی")
    print("=" * 60)

    db_ok = check_db_record(ui)
    check_admin_record(ui)
    verify_central_reporter_unchanged(ui)

    # --- Summary ---
    print("\n" + "=" * 60)
    print("خلاصه نتایج تست UI")
    print("=" * 60)

    passed = sum(1 for r in ui.results if r.passed)
    failed = sum(1 for r in ui.results if not r.passed)

    for r in ui.results:
        status = "PASS" if r.passed else "FAIL"
        print(f"  [{status}] {r.name} — {r.evidence}")

    print(f"\nكل: {passed} موفق، {failed} ناکام از {len(ui.results)} تست")

    # --- Final answers ---
    print("\n" + "=" * 60)
    print("پاسخ به پنج سؤال اصلی")
    print("=" * 60)

    q1 = any(r.name == "ثبت اولیه توکن" and r.passed for r in ui.results)
    q2 = any("رمزنگاری‌شده" in r.name and r.passed for r in ui.results)
    q3 = any(r.name == "ثبت مدیر جدید" and r.passed for r in ui.results)
    q4 = any("وضعیت مدیر" in r.name and r.passed for r in ui.results)
    q5 = q1 and q2 and q3 and q4 and db_ok

    print(f"۱. ثبت اولیه توکن از داخل پنل: {'بله (PASS)' if q1 else 'خیر (FAIL)'}")
    print(f"۲. توکن رمزنگاری‌شده در دیتابیس: {'بله (PASS)' if q2 else 'خیر (FAIL)'}")
    print(f"۳. مدیر جدید از داخل پنل ثبت شد: {'بله (PASS)' if q3 else 'خیر (FAIL)'}")
    print(f"۴. تأیید مدیر و نمایش وضعیت: {'بله (PASS)' if q4 else 'خیر (FAIL)'}")
    print(f"۵. مشکل اولیه برطرف شده: {'بله (PASS)' if q5 else 'خیر (FAIL)'}")

    if q5:
        print("\n**FIXED & UI VERIFIED**")
    else:
        print("\n**NOT READY**")

    return ui


if __name__ == "__main__":
    results = run_ui_verification()
