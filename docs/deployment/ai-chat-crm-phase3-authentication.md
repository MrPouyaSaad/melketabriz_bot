# AI Chat CRM — Phase 03: احراز هویت و امنیت

تاریخ: 2026-12-15 — Branch: `feature/ai-chat-crm` — Base: `f351362`

این سند خلاصهٔ معماری، قراردادها، تست‌ها و Rollback مرحلهٔ سوم است. هیچ Secret، رمز، توکن یا کلید خصوصی در آن نیست.

## ۱. معماری

- Realm مستقل `advisor24-ai-chat-crm` در Keycloak 26.3 موجود (`advisor24-keycloak`) طراحی شد. Realm فعلی `advisor24` و Clientها/کاربران آن دست‌نخورده ماندند.
- سه Client محرمانه با PKCE `S256`، Redirect دقیق و بدون Wildcard، `fullScopeAllowed=false` و Scope Mapping دقیق:
  - `advisor24-ai-chat-crm-manager` → `https://axis-m4.advisor24.ir/auth/callback` — نقش `AI_CHAT_CRM_MANAGER`
  - `advisor24-ai-chat-crm-advisor` → `https://orbit-c9.advisor24.ir/auth/callback` — نقش `AI_CHAT_CRM_ADVISOR`
  - `advisor24-ai-chat-crm-superadmin` → `https://nexus-k7.advisor24.ir/auth/callback` — **غیرفعال** و رزرو مرحلهٔ آخر — نقش `AI_CHAT_CRM_SUPER_ADMIN`
- هر پنل یک اپلیکیشن مستقل (`ai_chat/web/ai_chat_crm_auth_app.py`) با کوکی نشست و CSRF مستقل، CORS دقیق و نقش مستقل دارد. اپلیکیشن سوپرادمین همهٔ مسیرها را `503` می‌دهد.
- `deploy/keycloak/advisor24-ai-chat-crm-realm.json`: قالب بدون Secret؛ Secretها در زمان اجرا از محیط تزریق می‌شوند (`scripts/ai_chat_crm_keycloak.py`).

## ۲. نقش‌ها و مجوزها

- مدیر: مدیریت عملیاتی مشتریان، مشاوران، ارجاع و پیگیری؛ بدون دسترسی به تنظیمات سوپرادمین و پنل سوپرادمین.
- مشاور: فقط مشتری/پروندهٔ ارجاع‌شده به خود؛ بدون تغییر نقش یا سطح دسترسی.
- سوپرادمین: رزرو شده؛ ورود و پنل آن فعال نیست.
- هر حساب باید دقیقاً یک نقش CRM داشته باشد و Token باید نقش همان پنل را داشته باشد.
- قراردادهای `ai_chat/core/ai_chat_crm_authorization.py`: `can`، `require_permission`، `authorize_customer_access`، `authorize_case_access`، `can_assign_role` (مدیر فقط `AI_CHAT_CRM_ADVISOR`)، و `validate_advisor_invitation` برای مرحلهٔ ۵ (نقش فقط مشاور، شناسهٔ عددی بله، هش لینک یک‌بارمصرف با انقضای حداکثر ۲۴ ساعت، بدون رمز دائمی).

## ۳. نشست، CSRF، CORS و Logout

- کوکی‌ها Host-only (بدون `Domain`)، `Secure`، `SameSite=Lax`؛ کوکی نشست `HttpOnly` و با نام مستقل هر پنل (`aiccrm_manager_session` / `aiccrm_advisor_session`).
- کوکی‌های Flow (`state`، `nonce`، `verifier`) فقط روی `/auth` و ۳۰۰ ثانیه و پس از Callback حذف می‌شوند.
- Access/Refresh/ID Token فقط رمزنگاری‌شده در جدول نشست سمت سرور ذخیره می‌شوند؛ در مرورگر، LocalStorage یا پاسخ API نیستند.
- پس از ورود، شناسهٔ نشست جدید صادر و نشست قبلی همان پنل ابطال می‌شود (ضد Session Fixation).
- انقضای مطلق ۸ ساعت و Idle ۳۰ دقیقه؛ بررسی زندهٔ حساب با Introspection و چرخش Refresh Token (`revokeRefreshToken=true`، `maxReuse=0`).
- CSRF با هدر `X-CSRF-Token` + کوکی CSRF + هش ذخیره‌شده در نشست + بررسی `Origin` دقیق + رد `Sec-Fetch-Site: cross-site`.
- Logout نشست محلی را ابطال، Refresh Token را در Keycloak Revoke و کوکی‌ها را حذف می‌کند. `prompt=login` مانع ورود خودکار SSO بین پنل‌ها می‌شود؛ انتقال کوکی یا ورود مشاور از Client مدیر توسط Backend `401/403` می‌گیرد.
- درخواست ورود `prompt=login` دارد و Keycloak SSO خاموش است.

## ۴. امنیت حساب و Audit

- `registrationAllowed=false`؛ هیچ ثبت‌نام عمومی یا کاربر پیش‌فرض در قالب نیست.
- Brute Force: آستانهٔ ۵ خطا، انتظار افزایشی ۶۰ ثانیه، حداکثر ۹۰۰ ثانیه؛ App Limiter نیز ۵ خطا در ۱۵ دقیقه → بلاک ۱۵ دقیقه و `429`.
- Password Policy: حداقل ۱۲ کاراکتر + حروف بزرگ/کوچک/رقم/کاراکتر خاص + `notUsername` + `passwordHistory(5)`.
- TOTP: سیاست `totp`، ۶ رقم، ۳۰ ثانیه؛ Required Action `CONFIGURE_TOTP` با `defaultAction=true`؛ ورود بدون TOTP برای حساب جدید کامل نمی‌شود.
- غیرفعال‌سازی حساب با `disable-user` و ابطال نشست‌ها؛ Reset رمز با `reset-user-password` (رمز موقت تصادفی + Required Action + ابطال نشست).
- بازیابی Self-service رمز از طریق ایمیل به SMTP نیاز دارد و تست/پیکربندی نشد؛ PASS اعلام نمی‌شود.
- جدول‌های `ai_chat_crm_auth_sessions`، `ai_chat_crm_audit_events`، `ai_chat_crm_login_throttles` با Metadata جدا؛ اسکریپت `scripts/migrate_ai_chat_crm_auth.py` (پیش‌فرض بررسی؛ `--apply` فقط با پشتیبان و تأیید).
- رویدادهای Audit: `login_success`، `login_failure`، `logout`، `unauthorized_access`، `account_created`، `role_changed`، `account_disabled`، `session_revoked`، `security_settings_changed`. Redaction کلیدهای حساس و الگوهای JWT را حذف می‌کند؛ IP فقط هش می‌شود و Token/رمز/Cookie در Audit و Log ثبت نمی‌شود.

## ۵. ایجاد امن حساب اولیهٔ مدیر

پس از تأیید مالک و پشتیبان‌گیری:

1. `python scripts/ai_chat_crm_keycloak.py plan`
2. `python scripts/ai_chat_crm_keycloak.py apply-realm --apply` (اگر Realm وجود داشته باشد بازنویسی نمی‌کند)
3. `python scripts/ai_chat_crm_keycloak.py bootstrap-user --username <owner-chosen-username> --role manager --apply`
   رمز موقت تصادفی فقط یک بار چاپ می‌شود؛ حساب با Required Actionهای `UPDATE_PASSWORD` و `CONFIGURE_TOTP` ساخته می‌شود و مدیر باید رمز شخصی و TOTP را تکمیل کند. هیچ نام کاربری یا رمزی Hardcode نشده است.

حساب واقعی مدیر در Production ساخته نشد؛ حساب‌های آزمایشی فقط در Keycloak موقت ایزوله ساخته و با حذف آن پاک شدند.

## ۶. قرارداد ایجاد مشاور (مرحلهٔ ۵)

`validate_advisor_invitation` ورودی امن را می‌سنجد: نقش فقط `AI_CHAT_CRM_ADVISOR`، نام کاربری معتبر، شناسهٔ عددی تأییدشدهٔ بله، هش SHA-256 لینک یک‌بارمصرف با انقضا (حداکثر ۲۴ ساعت)، و رد هرگونه رمز دائمی. مدیر فقط می‌تواند نقش مشاور بدهد. فرم، پیام بله و دعوت‌نامه در این مرحله ساخته نشد.

## ۷. نتیجهٔ تست‌های واقعی

- تست‌های ایزولهٔ محلی `scripts/test_ai_chat_crm_auth.py`: **۱۷ تست، همه PASS** (ورود مدیر/مشاور، رد رمز/State/Code نامعتبر، جداسازی پنل‌ها، رد بدون احراز هویت، توکن نامعتبر/منقضی، Audience اشتباه، نقش نامعتبر/دوگانه، جلوگیری از ارتقای نقش، چرخش Refresh و رد استفادهٔ مجدد، Logout، ابطال نشست، غیرفعال‌سازی حساب، Host-only بودن کوکی‌ها، CSRF و CORS، محدودیت تلاش ناموفق، عدم ثبت Secret در Log/Audit، قراردادهای دسترسی و قالب Realm).
- تست واقعی روی کانتینر موقت و ایزولهٔ Keycloak `26.3.5` (`scripts/ai_chat_crm_keycloak_smoke.py`): **۲۷ بررسی، همه PASS** (ساخت Realm، غیرفعال بودن ثبت‌نام، Brute Force، TOTP، چرخش Refresh، رویدادها، Password Policy، Clientها/PKCE/Redirect دقیق، نقش‌ها، رد رمز و TOTP اشتباه، ورود مدیر و مشاور با TOTP، وجود نقش در ID Token و Introspection، رد نقش متقابل توسط Backend، Revocation، Logout ادمین، غیرفعال‌سازی حساب، اجبار Required Actionها و قفل موقت پس از ۵ خطا). کانتینر و فایل‌های موقت پس از تست حذف شدند.
- بررسی Production: کانتینر `advisor24-keycloak` فعال ماند؛ Realmهای `advisor24` و `master` تغییر نکردند؛ `nginx`، `advisor24-web@production`، `advisor24-worker@production`، `advisor24-reporter@production` فعال ماندند؛ `https://advisor24.ir/ai-chat` کد `200` و هر سه زیردامنه کد `503` دادند.

## ۸. تغییرات Production لازم در آینده و Rollback

هیچ تغییر Production در این مرحله اعمال نشد. برای فعال‌سازی آینده پس از تأیید مالک: پشتیبان Keycloak، تنظیم Secretها و `AI_CHAT_CRM_TOKEN_ENCRYPTION_KEY` در محیط سرور (خارج از Git)، `apply-realm`، `migrate_ai_chat_crm_auth.py --apply`، `bootstrap-user`، و سپس اتصال Nginx هر پنل به Upstream مستقل.

Rollback: `python scripts/ai_chat_crm_keycloak.py rollback --apply` فقط Realm `advisor24-ai-chat-crm` را حذف می‌کند؛ جدول‌های Auth در صورت نیاز و پس از پشتیبان حذف می‌شوند؛ حذف متغیرهای `AI_CHAT_CRM_*` پنل‌ها را Fail Closed می‌کند؛ کد با بازگشت Commit یا `git switch feature/ai-chat-ahmadi-v2` برمی‌گردد. Realmهای `advisor24` و `master` دست‌نخورده می‌مانند.
