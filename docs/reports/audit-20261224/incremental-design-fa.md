# طراحی سیستم افزایشی — رفع ممیزی Advisor24 AI Chat

> نسخه ۱٫۰ | تاریخ: ۲۴ دسامبر ۲۰۲۶ | مالک: معمار (Gao)
> ورودی: `incremental-prd-fa.md`، `production-evidence.md`، `audit-report-fa.md`
> اصل حاکم: **افزایشی، کوچک، قابل برگشت.** هیچ بازنویسی، هیچ تغییر منطق جست‌وجو/معنای داده/صلاحیت دسترسی.

---

## ۱. خلاصهٔ راهکار و پاسخ پرسش‌های فنی (Q1–Q9)

### Q1 — آیا پاسخ جست‌وجو «تعداد تأییدشدهٔ کل» دارد؟ (C11)

**نه.** زنجیرهٔ کامل بررسی شد:

| لایه | مکان | یافته |
|---|---|---|
| رویداد SSE | `ai_chat/web/ai_chat_routes.py:1735-1746` | `event("cards", {"cards": [...]})` — فقط آرایه؛ کلید `total` وجود ندارد |
| صفحه‌بندی | `ai_chat/web/ai_chat_routes.py:1689-1699` | `while not _unshown(cache): scripted_search_page(...)`؛ `source_page` صفحه‌به‌صفحه جلو می‌رود و **همیشه** ۲۴ کاندید درخواست می‌کند |
| جست‌وجو | `apps/web/central_conversation.py:1314` | `candidate_properties(requirements, page=page_no, shortlist_size=24)` — قرارداد «صفحه» است، نه «کل» |
| پاسخ پیام | `ai_chat_routes.py:1801-1810` | `answer` فقط `content/cards/buttons/status` دارد |

نتیجه: طبق تصمیم D5، **«۱ از N» حذف می‌شود** و فقط «دلیل تطابق یک‌خطی» نمایش داده می‌شود.
مکمل سروری (کم‌ریسک، افزایشی): در شاخهٔ تک‌کارتی، `batch_note` که اکنون رشتهٔ خالی است (`ai_chat_routes.py:1703`) با یک `match_note()` از فیلترهای **تأییدشدهٔ** `next_state["collected_answers"]` پر شود (محله/بودجه/متراژ؛ بدون هیچ عدد ساختگی). این متن از قبل در همان مسیر به `answer["content"]` و `delta` می‌رود، پس **هیچ تغییر قراردادی** لازم نیست.
تنها جایی که «N» واقعاً از سرور می‌آید کمپین است: `ai_chat_crm_campaigns.py:1374` (`"count": len(rows)`) و JS در `ai-chat.js:3992` از آن استفاده می‌کند — الگوی درست، ولی برای جست‌وجوی چت قابل استخراج نیست.

### Q2 — آیا لینک اشتراک/پیلود عمومی به `code` داخلی وابسته است؟ (G11)

**بله، ساختاری و غیرقابل حذف در این افزایش.** `code` کلید آدرس است در:

- `GET /ai-chat/a/{property_code}` → `ai_chat_routes.py:1003`؛ ساخت URL در `ai-chat.js:3189-3193` (`sharedAdUrl`) → `…/a/<code>`
- `GET /ai-chat/shared/{property_code}` → `ai_chat_routes.py:1021` (اعتبارسنجی `^[0-9]{1,32}$`)
- `GET /ai-chat/shared-similar/{property_code}` → `ai_chat_routes.py:619`
- `POST /ai-chat/cards/{property_code}/like` (:854)، `/adoption` (:1061)، `GET …/details` (:1110)
- `openSharedAd(code)` در `ai-chat.js:3932-3940` و `sharedCodeFromLocation()` (:3829)
- کمپین: `public_data` ردیف‌ها را از `public_property()` می‌سازد (`ai_chat_crm_campaigns.py:1357`)

نتیجه: **`public_id` جدید ساخته نمی‌شود** (نیازمند جدول نقشه‌برداری + migration + تغییر ۷ مسیر ⇒ خارج از دامنه).
دامنهٔ واقعی G11 = **حذف نمایش متنی کد** از نمای عمومی و از payload اشتراک:
`ai-chat.js:2196` (`pd-code` در گالری)، `:2747` (`rows.push(['کد فایل', …])` در دیالوگ بازدید)، `:6643` و `:3759` (عنوان جایگزین «کد فایل N»)، و `#gallery-code` در `ai_chat.html:210`.
**مهم:** حذف `<div id="gallery-code">` از DOM ممنوع است (تست‌های موجود به ساختار گالری وابسته‌اند)؛ فقط `hidden` بماند و پر نشود.

### Q3 — idempotency از قبل هست؟ (F01/C12/F02/N04)

**بله، سمت سرور کامل است؛ فرانت از آن استفاده نمی‌کند.**

| مکانیزم | شاهد |
|---|---|
| `message_id` = 24 هگز | `ai_chat_routes.py:1476-1483` (فیلد مجاز + اعتبارسنجی) |
| جلوگیری از تکرار | `ai_chat_store.py:773-777` → `ChatConflict("duplicate_message")` → HTTP 409 در `ai_chat_routes.py:1511-1512` |
| `retry` = id پیام دستیار | `ai_chat_store.py:778-782` (برش تاریخچه تا آن پیام) |
| `batch_token` | `ai_chat_routes.py:1663` (`batches_map.get(batch_token)`) → همان یک کارت، `:1669-1683` |
| اعتبارسنجی توکن | `^[A-Za-z0-9-]+$`، طول ≤ ۶۴ (:1482) |
| سقف حافظه | `while len(batches_map) > 10: pop` (:1714) |

فرانت: `send()` در `ai-chat.js:5925`؛ `clientMessageId = createMessageId()` (:5976) با `message_id` فرستاده می‌شود (:6008)؛ `pendingBatchToken` (:240، ساخته در :5965) **فقط در موفقیت پاک می‌شود** (:6271-6273) ⇒ retry همان `batch_token` را می‌فرستد. یعنی F01/C12 امروز «درست» است ولی UX خطا/retry ندارد.

**`POST /ai-chat/contact` idempotent است:** `register_contact` یک upsert کلیدشده با توکن نشست است (`ai_chat_store.py:744` → `ChatCRM.register_chat_contact`)، `edit=True` فقط اجازهٔ ویرایش می‌دهد؛ دو کلیک سریع = یک رکورد. کدهای خطا: `verified_mobile`، `contact_conflict`، `invalid_contact|invalid_name` (`ai_chat_routes.py:721-731`). **شکاف:** این ۴۰۹ها امروز فقط `detail` فارسی دارند و فرانت آن‌ها را با regex تشخیص می‌دهد (`ai-chat.js:6204`). با افزودن `error.code` (بخش ۳) این تشخیص قطعی می‌شود.

### Q4 — آیا منبع سه‌حالته (true/false/unknown) برای امکانات هست؟ (C07/C08)

**نه — و ساختش تغییر معنای داده است.** مسیر داده:

`core/property_engine/normalizer.py:242-266` → `options[]`؛ خط ۲۵۰ صریحاً گزینه‌های `false/0/"ندارد"` را **دور می‌ریزد**:
`present not in (False, 0, "0", "false", "False", "ندارد")`.
⇒ `amenity_items` = فقط «تأییدشده موجود». غایب ≡ نامعلوم. `models.py:109` هم فقط `amenities: list[str]` دارد.
`core/filing_review.py:258-266`: `specs["amenity_items"] = _clean_amenities(prop.amenities)`؛ `advantages` از متن آزاد `legacy["amenities"]`؛ `details` از `clean_display_items`؛ `description` از `descriptions` (redact شده).
`CARD_PUBLIC_FIELDS` در `ai_chat_routes.py:97-129` هر دو (`amenity_items`, `advantages`, `details`, `description`) را می‌فرستد؛ `public_cards` (:145-175) sanitize می‌کند.
فرانت: `buildGalleryAmenities` (`ai-chat.js:2105`) با `NEGATIVE_AMENITY_RE` (:2103) هر متن منفی — از جمله «بدون آسانسور» در `advantages` — را **عمداً حذف می‌کند**؛ `cardAmenities` (:2128) سقف ۴ + «+N» دارد.

تصمیم: **C07 در این افزایش «نشان منفی» تولید نمی‌کند** (استنتاج از متن آزاد صریحاً ممنوع است). تنها راه درست و کم‌ریسک: جمع‌آوری **افزایشی** گزینه‌های صریحاً منفی در فیلدی جدید `amenity_absent` (پشت فلگ `AI_CHAT_AMENITY_NEGATIVES=1`، پیش‌فرض خاموش) و رندر نشان «بدون X» فقط وقتی فیلد حاضر باشد؛ در غیر این صورت حالت unknown = هیچ نشانی. C08 (ترتیب: آسانسور، پارکینگ، انباری، سپس بقیه) کاملاً فرانت و بدون تغییر داده انجام می‌شود.

### Q5 — ترتیب امن انتشار برای FEATURE_RELEASE (N01)

وضعیت فعلی: `deploy/release.py:1750-1776` → `stop_units` (:1752) → `backup` (:1753، شامل `pg_dump` در :1129 و اسنپ‌شات unit‌ها در :1112-1128) → `install_units` (:1769) → `atomic_switch` (:1770) → `start_and_verify` (:1771).
`install_units` برای `ai_chat_crm` (`:858-866`) فقط ۳ تمپلیت را نصب و `daemon-reload` می‌کند؛ **unit وب را دست نمی‌زند** (`unit_templates` :1168-1173). `atomic_switch` (:1026-1034) جابه‌جایی symlink اتمیک، بدون توقف.
پس ۵۶ ثانیهٔ قطعی = `pg_dump` (۱۵s) + نصب unit + `daemon-reload` (۳s) + چک‌های `systemd-properties` (۶s) — همه بعد از stop وب.
`daemon-reload` در حال اجرا بودن سرویس‌ها امن است (سرویس در حال اجرا با تنظیمات قدیمی ادامه می‌دهد؛ تغییرات در start بعدی اعمال می‌شود) و `pg_dump` اسنپ‌شات تراکنشی سازگار می‌دهد؛ بکاپ sqlite هم با `sqlite3.backup` آنلاین‌امن است (`:1757-1765`).

**ترتیب جدید — فقط برای `RELEASE_SCOPE_FEATURE`** (شاخهٔ FULL دست‌نخورده می‌ماند):

```
1 runtime_snapshot
2 backup()            # pg_dump + اسنپ‌شات unit + env   (وب در حال سرویس)
3 sqlite backup       # sqlite3.backup، آنلاین‌امن
4 stop_units(subset=NON_WEB)   # پنل‌ها/worker‌ها (بدون اثر کاربر)
5 install_units + daemon-reload
6 stop_units(subset=CRITICAL)  # ← شروع پنجرهٔ قطعی: [WEB_UNIT, REPORTER_UNIT]
7 atomic_switch
8 start_and_verify             # وب اول start می‌شود
```

تغییرات کد لازم:
- `stop_units(config, units: list[str] | None = None)` — فیلتر لیست؛ منطق REFRESH_TIMER فقط در فراخوانی بدون فیلتر (فعلی).
- `CRITICAL_STOP_UNITS = ("WEB_UNIT", "REPORTER_UNIT")`؛ `NON_WEB = بقیهٔ affected_services`.
- `start_and_verify`: برای feature، `WEB_UNIT` **اول** start شود (امروز ۶اُم است، :1630-1632) — ۱ تا ۳ ثانیه صرفه‌جویی مستقیم در پنجره.
- `_deploy_locked`: جای `writers_stopping` یک `phase` بولی: `services_touched` (قبل از اولین stop) + `units_changed` (قبل از install، مثل امروز :1768).
  مهار rollback: اگر `not services_touched and not units_changed` ⇒ **بدون دست‌زدن به سرویس‌ها** خطای اصلی re-raise (شکست بکاپ/آماده‌سازی دیگر وب سالم را نمی‌خواباند). در غیر این صورت مسیر rollback امروزی (:1788-1804) بدون تغییر اجرا می‌شود ⇒ `test_original_and_rollback_errors_both_reported` سبز می‌ماند چون `units_changed` قبل از `install_units` ست می‌شود.
- **ناوردا‌های rollback:** (۱) `backup()` همیشه قبل از `install_units` تا اسنپ‌شات unit قدیمی موجود باشد (`restore_units` :1145)؛ (۲) `units_changed=True` پیش از نصب؛ (۳) `atomic_switch(previous)` فقط پس از `restore_units`؛ (۴) rollback همیشه `stop_units(config)` کامل را صدا می‌زند (توقف unit متوقف‌شده idempotent است).
- پنجرهٔ انتظار: توقف وب+reporter ≈ ۱–۲s، switch < ۰٫۱s، start وب ≈ ۱s، boot ≈ ۵s ⇒ **≤ ۱۰s** (M1) و app-ready ≤ ۵s (M2).

تست‌های جدید در `scripts/test_feature_release.py` (سبک موجود: `patch.object(r,'run_command')` + ثبت ترتیب):
`test_feature_backup_and_install_happen_before_web_stop` (ترتیب رخدادها)، `test_feature_stop_is_split_into_workers_then_web`، `test_feature_start_starts_web_first`، `test_backup_failure_does_not_stop_services`، `test_install_failure_restores_units_without_web_outage`.

### Q6 — request-ID و لاگ خطا برای ۶ مسیر

**میدلور موجود است؛ نیاز به توسعهٔ کوچک، نه ساخت.** `apps/web/main.py:344-375` (`operational_observability`): `x-request-id` ورودی را اعتبارسنجی می‌کند، در نبودش `new_correlation_id()` می‌سازد، هدر `X-Request-ID` را ست می‌کند (:361) و برای `status>=500` یا `403/429` با `record_log(...)` لاگ می‌زند. `TrustedHostMiddleware` در :62 اضافه شده و ترتیب میدلورها را تعیین می‌کند (این میدلور بیرونی‌ترین لایهٔ کاربر است).
`record_log` (`core/app_logging.py:211-215`) کلید ثابت دارد: `level, category, message, technical_detail, correlation_id, service, component, error_type, http_status, duration_ms, queued` ⇒ **وضعیت upstream در `message` می‌رود، بدون تغییر اسکیما.**

**نکتهٔ ساختاری مهم:** production با `apps.web.main:app` اجرا می‌شود (`web_server.py:10`) ولی هارنس تست‌های موجود (`scripts/test_ai_chat.py:12`) `ai_chat.web.ai_chat_app.app` را import می‌کند که **هیچ میدلوری ندارد**. اگر منطق در `apps/web/main.py` بماند، قرارداد request-ID/خطا در تست قابل اثبات نیست و دو اپ از هم واگرا می‌شوند. ⇒ میدلور به یک ماژول کوچک و بدون‌وابستگی منتقل شود: `core/web_observability.py` با `install_observability(app)` و `error_response(request, exc)`؛ هر دو اپ آن را صدا بزنند (`apps/web/main.py` و `ai_chat/web/ai_chat_app.py`). این انتقال رفتار production را عوض نمی‌کند (همان کد، همان ترتیب).

تغییرات:
1. `request.state.request_id = correlation_id` قبل از `call_next` (تا هندلر استثنا آن را ببیند).
2. شرط لاگ گسترش یابد: برای ۶ مسیر (`/ai-chat/messages`, `/contact`, `/campaigns`, `/activity`, `/history`, `/story/access/me`) در هر `status >= 400` یا `duration_ms > 2000` یک خط INFO/WARNING با `message=f"ai_chat request · {method} {route} · status={status} · upstream={state} · ms={dur}"`، `correlation_id=request_id`، `http_status`، `duration_ms`. `upstream` ∈ `{ok, unavailable, timeout}` که از نوع پاسخ استنتاج می‌شود (بدون PII؛ هیچ query string لاگ نمی‌شود چون لینک‌های راه‌انداز اعتبارنامهٔ یک‌بارمصرف دارند).
3. `HEADERS` در `ai_chat_routes.py:80-85` **دست‌نخورده** (CSP در `shared_ad_page` :1007-1014 هم دست‌نخورده)؛ `X-Request-ID` فقط در میدلور سراسری ست می‌شود.
4. هندلر استثنا برای `/ai-chat*`: پاسخ خطا **شکل امروزی را حفظ می‌کند** و فقط یک کلید اضافه می‌گیرد:
   `{"detail": "...", "error": {"code": "...", "request_id": "..."}}` — سازگار با همهٔ مصرف‌کننده‌های فعلی (`data.detail`).

### Q7 — نقاط تماس فرانت (نقشهٔ P1/P2)

| گروه | فایل:خط | نقطهٔ تغییر |
|---|---|---|
| api/retry | `ai-chat.js:5687` `api()` | تنها گلوگاه fetch؛ مدل خطای ساخت‌یافته اینجا |
| پیام/جریان | `:5925` `send()`، `:240` `pendingBatchToken`، `:6272` | retry/abort/idempotency |
| نشست | `:5750` `load()`، `:5594` `sync()` | حالت «سرویس در حال به‌روزرسانی» |
| پنل‌ها | `:6903` `renderCampaignsPanel` (retry دارد)، `:6605` `renderHistoryPanel` (retry **ندارد**)، `:6998` `renderChatHistory` (retry **ندارد**)، `:6937` `setTab` | حالت error/empty متمایز |
| تاریخچه | `:6985` `closeHistory` … `:7114` | a11y drawer (P08) |
| استوری | `:126` `refreshStoryAccess` (حالت error → دکمه را نشان می‌دهد) | tri-state (F06) |
| گالری | `:2609` `showLightbox`، `:1931` `renderLightboxPhoto`، `:2549` `loadLightboxDetails`، `:1500` `buildGallerySlides`، `:1833` dots | dialog/a11y/zoom/loading |
| کارت | `:4229` `renderPropertyCards`، `:1379` `cardSpecs`، `:2128` `cardAmenities`، `:2105` `buildGalleryAmenities`، `:2249` `buildYearSegment` | C01–C12 |
| فرم‌ها | `:4702` `renderRegionSelectorInto`، `:5015` `renderBudgetSelectorInto` | R/B |
| شل | `:373` `createWelcomeBubble`، `:430` `createHero`، `:1118` `updateControls`، `:1094` `alignLatestQuestion`، `:1085` `bottom`، `:622` `showToast` | U/L |
| CSS | `ai-chat.css` `:6639` `.chat-toast` (z=60)، `:5090` `#stop` (z=12)، `:2717/4837` `.composer-area`، `:5435` drawer (z=40/41)، `:5440` `.tabbar` | لایه‌بندی و توکن‌ها |
| قالب | `ai_chat.html:175` `#property-lightbox` (`<dialog>` ⇒ role ضمنی)، `:210` `#gallery-code`، `:33` `#history-open`، `:121` `#to-bottom`، `:123` `#stop` | aria/role |

### Q8 — برنامهٔ آزمون امنیتی S01–S13

| مورد | پوشش فعلی | قضاوت |
|---|---|---|
| S01 Permissions-Policy | ندارد | **جدید** (پایین) |
| S03/S04 جداسازی نشست | `scripts/test_ai_chat.py:99` (`test_session_isolation_and_forgery`)، `:113` (cross-origin)، `:117` (هدر اجباری) | نیمه؛ **جدید**: cross-session روی `/history/{id}`, `/activity`, `/contact` با fixture |
| S05 خروج | ندارد | **جدید** (`DELETE /session` + کوکی `HttpOnly/SameSite` در `test_ai_chat.py:67-78` پوشش دارد) |
| S06 اعتبارسنجی/اسپم | `test_ai_chat_contact_route.py:45-80`، `NAME_RE` (`ai_chat_routes.py:89`)، `limit()` (:184) | نیمه؛ **جدید**: کاراکتر کنترل، طول، rate limit تماس |
| S07 نشت دادهٔ داخلی | `public_cards` + `CARD_PUBLIC_FIELDS` (:97-175)، `provider_history` (:131) | نیمه؛ **جدید**: fixture با marker و بررسی DOM/پیلود اشتراک |
| S08 لینک اشتراک | `test_ai_chat_shared_ad.py` (اسکریپت Playwright با سرور واقعی، `check()`-محور: کارت بدون لاگین، عدم افشای آگهی منتشرنشده، جریان مهمان→تماس→بازدید) | نیمه؛ **جدید**: نبود session/پروفایل/تاریخچه در پاسخ؛ همان هارنس برای S07 قابل استفاده است |
| S09 استوری | `test_ai_chat_story_links.py`، `ai_chat_story_access.py` | نیمه؛ **جدید**: نقش غیرمجاز |
| S10 درخواست بازدید تکراری | `test_central_customer.py:133` (`…persist_remove_and_confirm_once`)، `:222` (`…registered_once_without_assignment`) | **پوشش‌دار**؛ فقط باید در QA گزارش شود |
| S11 لاگ امن | `test_ai_chat.py:145` (`provider_error…hides_details`) | نیمه؛ **جدید**: نبود شماره/نام در لاگ |
| S12 rate limit | `test_ai_chat.py:130` (`rate_limit_survives_cookie_reset`)، `quota` (`ai_chat_store.py:96`) | **پوشش‌دار**؛ گسترش برای `/contact` |
| S13 نشت در storage | ندارد | **جدید** (localStorage/sessionStorage/کش) |

مجری‌های سمت سرور که باید در گزارش QA به‌عنوان «مالک کنترل» ذکر شوند: `session()` (`ai_chat_routes.py:257`)، `_history_token` (:510)، `service_context` (:201)، `ChatStore.begin/read` (`ai_chat_store.py:749`)، `CentralCRM.customer_activity` (فراخوانی :593)، `limit()`+`quota`، `check_origin` (:193).

**S01 — قابلیت‌های واقعاً لازم:** جست‌وجوی کل مخزن: `getUserMedia` فقط در `ai_chat/panels/superadmin/tour-demo/capture.js:571-585` (اسکن تور، `audio:false`) که با اسکریپت staging جدا (`scripts/tour_camera_staging.py`) سرو می‌شود، **نه** در اپ production. `geolocation` هیچ‌جا استفاده نمی‌شود. ⇒ سیاست سراسری «همه‌چیز بسته»:
`Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=(), magnetometer=(), gyroscope=(), accelerometer=(), display-capture=(), interest-cohort=()`
محل: میدلور `private_data_headers` (`apps/web/main.py:377-413`) که همین حالا `X-Content-Type-Options`/HSTS/X-Frame-Options را برای همهٔ پاسخ‌ها ست می‌کند.

### Q9 — مسیر نوشتن `share_cache.json`

`bot/share_api.py:28` → `_CACHE_FILE = Path(__file__).parent.parent / "share_cache.json"` = ریشهٔ release (read-only در production). خواندن/نوشتن `BOT_SHARE_CACHE_FILE` را می‌خوانند (:45، :57) ولی production آن را ست نکرده (`deploy/production.env.example:20` خالی؛ `core/runtime.py:242` فقط برای فرزندان bot ست می‌کند).
مسیرهای نوشتنی موجود: `RECEIPT_STORAGE_ROOT=/opt/advisor24/runtime_data` (در `production.env.example:17`) که همان `RUNTIME_DATA_ROOT` در `stable_paths` (`release.py:667-670`) است؛ همچنین `AI_CHAT_DB_PATH` پیش‌فرض `runtime_data/ai_chat.sqlite3` (`ai_chat_routes.py:177-178`).

زنجیرهٔ حل مسیر جدید (تابع `_cache_path()`):
`BOT_SHARE_CACHE_FILE` → `BOT_DATA_DIR/share_cache.json` → `RUNTIME_DATA_ROOT/share_cache.json` → `RECEIPT_STORAGE_ROOT/share_cache.json` → `<repo>/runtime_data/share_cache.json`.
رفتار خطا: یک بار `WARNING` («cache disabled; path not writable: <path>») و سپس خاموشی کامل کش در حافظه (بدون تکرار لاگ)؛ `runtime_data/` و `share_cache.json` از قبل در `.gitignore` (:25، :13) هستند. تست‌های موجود از `BOT_SHARE_CACHE_FILE` استفاده می‌کنند (`scripts/smoke_property_delivery.py:23`) و دست‌نخورده می‌مانند.

---

## ۲. فهرست فایل‌ها و تغییرات

| فایل | تغییر | ریسک | برگشت‌پذیر |
|---|---|---|---|
| `deploy/release.py` | ترتیب feature-scope، `stop_units(units=)`, `start_and_verify` وب‌اول، گارد `services_touched` | بالا (ops) — فقط با تأیید اپراتور | بله (revert commit؛ ساختار بکاپ تغییر نمی‌کند) |
| `scripts/test_feature_release.py` | ۵ تست ترتیب/rollback جدید | کم | بله |
| `deploy/nginx/advisor24.conf.example` | `error_page` + `location @maintenance` (503 JSON + `Retry-After` + `X-Request-ID`)، `log_format` بدون query | بالا (ops) | بله |
| `apps/web/main.py` | `Permissions-Policy`، `request.state.request_id`، لاگ ۶ مسیر، هندلر خطای `/ai-chat` با `error{code,request_id}` | متوسط | بله (کلید افزوده) |
| `core/web_observability.py` (جدید) | استخراج میدلور قابل‌تست `install_observability(app)` + `error_response()`؛ مصرف توسط `apps/web/main.py` و `ai_chat/web/ai_chat_app.py` | متوسط (مسیر production) | بله |
| `ai_chat/web/ai_chat_routes.py` | `X-Error-Code` روی ۸ خطای قابل‌تشخیص، `match_note()` برای C11 | کم | بله |
| `bot/share_api.py` | `_cache_path()` + لاگ یک‌باره | کم | بله |
| `core/property_engine/normalizer.py` + `core/filing_review.py` | جمع‌آوری `amenity_absent` پشت فلگ (افزایشی) | متوسط (داده) — با فلگ خاموش | بله (فلگ) |
| `ai_chat/web/static/js/ai-chat.js` | `ApiError`/`withRetry`، state machine، پنل‌ها، گالری، کارت، شل | بالا (۷۲۰۰ خط) | بله (PR‌های کوچک) |
| `ai_chat/web/static/css/ai-chat.css` | توکن‌های جدید، لایه‌های z، ۴۴px، کنتراست تم روشن | متوسط | بله |
| `ai_chat/web/templates/ai_chat.html` | `role="dialog"`/`aria-modal` روی lightbox، `aria-label` آیکون تاریخچه، حذف «پاسخ کامل» | کم | بله |
| `scripts/test_ai_chat_outage.py` (جدید) | تست یکپارچهٔ ۵۰۳/رتری | کم | بله |
| `scripts/test_ai_chat_security.py` (جدید) | S03–S13 با fixture ساختگی | کم | بله |
| `scripts/test_ai_chat_ui_audit.py` (جدید، Playwright) | هندسه/کنتراست/a11y در ۷ viewport × ۲ تم | کم | بله |

---

## ۳. قراردادها و رابط‌ها

### ۳٫۱ request-ID و لاگ

- ورودی: `X-Request-ID` معتبر (`[A-Za-z0-9._-]{1,64}`) بازاستفاده می‌شود، وگرنه تولید می‌شود.
- خروجی: هدر پاسخ `X-Request-ID` (همهٔ پاسخ‌ها، از جمله SSE و خطاها).
- بدنهٔ خطا: `{"detail": "<پیام فارسی موجود>", "error": {"code": "<slug>", "request_id": "<id>"}}`
  `code` از هدر داخلی `X-Error-Code` (اگر raise site ست کرده باشد) وگرنه `http_<status>`.
  کدهای الزامی: `duplicate_message`, `contact_required`, `message_in_flight`, `contact_conflict`, `verified_mobile`, `invalid_contact`, `session_expired`, `rate_limited`, `contact_required` (مترادف `contact_required` در `shared-similar` → `contact_required`).
- خط لاگ (بدون PII، بدون query string):
  `ai_chat request · POST /ai-chat/messages · status=409 · upstream=ok · ms=118` + `correlation_id` + `http_status` + `duration_ms` + `category="http.ai_chat"`.
  `upstream` ∈ `{ok, unavailable, timeout}`؛ مقدار از `status`/`error_type` استنتاج می‌شود.
- nginx (فقط پس از تأیید اپراتور): `$request_id` برای همبستگی بین لاگ nginx و اپ.

### ۳٫۲ پاسخ maintenance (N02)

```nginx
# در server بلوک advisor24.ir
log_format advisor24_api '$remote_addr "$request_method $uri" $status $body_bytes_sent '
                         'rid=$request_id rt=$request_time upstream=$upstream_status';
access_log /var/log/nginx/advisor24-api.log advisor24_api;   # فقط $uri، بدون query
error_page 502 503 504 = @maintenance;
location @maintenance {
    default_type application/json;
    add_header Retry-After 5 always;
    add_header X-Request-ID $request_id always;
    add_header Cache-Control "no-store" always;
    return 503 '{"error":{"code":"service_updating","message":"سرویس چند لحظه در حال به‌روزرسانی است؛ لطفاً دوباره تلاش کن.","retryable":true,"request_id":"$request_id"}}';
}
```
`location /` دست‌نخورده؛ `proxy_read_timeout 90s` حفظ می‌شود. هیچ ۵۰۲ HTML خامی به فرانت نمی‌رسد.
پاسخ ۵۰۳ با `Retry-After` ⇒ فرانت حالت «به‌روزرسانی» را نشان می‌دهد نه خطای عمومی.

### ۳٫۳ مدل خطای فرانت

`api()` یک `ApiError` می‌اندازد که **هم `Error` است** (`message` فارسی حفظ می‌شود تا همهٔ `catch (e) { e.message }`های موجود نشکنند) و هم فیلد دارد:

```js
class ApiError extends Error {         // نام: AIChatApiError (جلوگیری از برخورد نام)
  status;       // 0 = شبکه، 503 = maintenance، 409/429/500 …
  code;         // error.code یا 'network' | 'timeout' | 'maintenance' | 'http_<status>'
  requestId;    // از هدر X-Request-ID یا error.request_id
  retryable;    // true/false
  retryAfter;   // ثانیه (از Retry-After) یا null
}
```

### ۳٫۴ سیاست retry

| نوع درخواست | retry خودکار | تلاش | فاصله (ms) | کلید idempotency | یادداشت |
|---|---|---|---|---|---|
| `GET` (session/history/activity/campaigns/story) | بله | ۲ | ۴۰۰، ۱۲۰۰ | — | فقط `status=0`، `502/503/504`، `429` با `retryAfter` |
| `POST /ai-chat/messages` | **نه** خودکار | — | — | `message_id` + `batch_token` | کاربر با دکمهٔ retry؛ سرور ۴۰۹ `duplicate_message` ⇒ فرانت آن را «ثبت‌شده» می‌گیرد و `load()` می‌کند |
| `POST /ai-chat/contact` | بله | ۲ | ۶۰۰، ۱۵۰۰ | upsert نشستی (سرور idempotent) | دکمه غیرفعال تا پایان؛ فرم حفظ می‌شود |
| `POST /main-menu`, `/region-selection`, `/budget-range` | بله | ۲ | ۶۰۰، ۱۵۰۰ | upsert مرحله‌ای (D3) | خطای ثبت جریان را قطع نمی‌کند |
| `POST /cards/*/like`, `/adoption`, `/event` | نه | — | — | سرور idempotent | فقط دکمهٔ دستی |
| `POST /story/otp/*` | نه | — | — | — | rate limit سرور |
| `DELETE /session` | نه | — | — | — | — |

قواعد: (۱) `AbortError` هرگز retry نمی‌شود و خطا هم گزارش نمی‌شود؛ (۲) `4xx` هرگز retry نمی‌شود جز `429`؛ (۳) retry همیشه **همان بدنه** را می‌فرستد (کلیدها بازتولید نمی‌شوند)؛ (۴) پس از ۲ تلاش، خطا با `retryable=false` و کنترل «تلاش دوباره» دستی نمایش داده می‌شود.

### ۳٫۵ tri-state دسترسی استوری (F06)

`storyAccessState ∈ {'unknown','denied','allowed'}` از `data.status`:
`allowed` → `allowed`؛ هر یک از `unregistered|not_allowed|disabled|needs_bale_connect|verification_required` → `denied`؛ خطای شبکه/`status:'error'` → `unknown`.
قاعدهٔ رندر: در `unknown` هیچ CTA (`#profile-story`), هیچ برچسب (`#profile-status`) و هیچ `panelFresh` ثبت نمی‌شود. `phone` در پنل پروفایل **ماسک** می‌شود (`0912***6789`) و فقط در دیالوگ OTP کامل نشان داده می‌شود.

### ۳٫۶ گروه‌بندی فعالیت (P12)

`activity.visits[]` و `liked[]` و `recent` (از `localStorage`) در سه بلوک مجزا با `data-group` و برچسب‌های متمایز: `requested` → «درخواست ثبت‌شده» (فقط با `visit.id` واقعی)، `viewed` → «دیده‌شده»، `liked` → «پسندیده‌شده». هیچ برچسب «بازدید انجام‌شده» تا وقتی سرور وضعیت `completed` ندهد ساخته نمی‌شود.

### ۳٫۷ توکن‌های طراحی جدید (روی `:root` و `:root[data-theme="dark"]`)

| نام | light | dark | کاربرد / کنتراست |
|---|---|---|---|
| `--z-header` | 30 | 30 | `.header` |
| `--z-dock` | 40 | 40 | `.composer-area`, `.tabbar` |
| `--z-drawer` | 41 | 41 | `.history-drawer` |
| `--z-toast` | 60 | 60 | `.chat-toast` |
| `--z-stop` | 70 | 70 | `#stop` (باید بالای toast باشد — L02) |
| `--dock-h` | 64px | 64px | `padding-bottom` محتوا (U12) |
| `--content-max` | 720px | 720px | ستون محتوای مشترک (U03) |
| `--err-surface` | `#fdf2f2` | `#2a1a1d` | کارت خطا |
| `--err-border` | `#f0c2c2` | `#5a3438` | حاشیهٔ کارت خطا |
| `--err-text` | `#8c1d18` | `#ffd7d7` | متن خطا — نسبت محاسبه‌شده ۸٫۳:۱ (light) و ۱۲٫۶:۱ (dark) |
| `--ok-text` | `#0b6b4a` | `#7fe0b6` | متن موفقیت — ۶٫۵:۱ روی `#ffffff` |
| `--focus-ring` | `#1f66c9` | `#8bbcf6` | `outline: 2px solid` + `outline-offset: 2px` (۵٫۵:۱ روی سفید) |
| `--tap-min` | 44px | 44px | حداقل هدف لمس (M7) |

اندازه‌گیری نهایی کنتراست در QA (M8) روی همین توکن‌ها انجام می‌شود؛ مقادیر بالا فقط نقطهٔ شروع است.

### ۳٫۸ نام توابع/کلاس‌های جدید (جلوگیری از برخورد در فایل ۷۲۰۰ خطی)

توابع (همه درون IIFE موجود، بعد از `api()`): `AIChatApiError`, `isRetryable(error)`, `retryAfterMs(error)`, `withRetry(task, {attempts, delays})`, `classifyError(error)`, `outageBanner(show)`, `panelState(box, {state, title, body, retry})`, `panelErrorCard`, `maskPhone(value)`, `matchNoteFor(card)`, `amenityBadges(card)`, `orderAmenities(items)`, `setBusyScope(scope)`, `anchorScroll(target)`, `galleryZoom(delta)`, `galleryResetZoom()`, `trapFocus(dialog)`, `requestIdFooter(requestId)`.
کلاس/صفت‌های جدید: `.outage-banner[data-state]`, `.panel-error[data-code]`, `.panel-empty`, `.panel-skeleton`, `.retry-inline`, `.amenity-badge.is-negative`, `.card-cta-primary`, `.card-cta-secondary`, `.card-cta-tertiary`, `.card-facts-year`, `.card-facts-age`, `[data-request-id]`, `[data-focus-trap]`, `[data-gallery-zoom]`, `[data-story-access]`.
**ممنوع:** تغییر نام `.card-action-menu`, `.listing-jump`, `.next-property-btn`, `.listing-open`, `.visit-card-btn`, `.like-card-btn`, `#property-lightbox*`, `.pd-dot`, `.history-item*` (تست‌های موجود به آن‌ها وابسته‌اند).

---

## ۴. توالی‌ها

### ۴٫۱ انتشار feature (با rollback)

```mermaid
sequenceDiagram
    participant R as release.py
    participant S as systemd
    participant B as backup_dir
    R->>S: runtime_snapshot()
    R->>B: backup() [pg_dump + unit snapshot + env]  (وب سرویس‌دهنده)
    R->>B: sqlite3.backup(ai_chat.sqlite3)  (آنلاین‌امن)
    R->>S: stop_units(subset=NON_WEB)  (پنل/worker)
    R->>S: install_units() + daemon-reload
    Note over R,S: phase=units_changed
    R->>S: stop_units([WEB_UNIT, REPORTER_UNIT])  ← شروع قطعی
    R->>R: atomic_switch(new)  (<100ms)
    R->>S: start_and_verify()  (وب اول)
    S-->>R: /health 200  ← پایان قطعی (≤10s)
    alt شکست قبل از اولین stop
        R->>R: re-raise (سرویس دست‌نخورده)
    else شکست بعد از units_changed
        R->>S: stop_units(all)
        R->>B: restore_units()
        R->>R: atomic_switch(previous)
        R->>S: restore_runtime(states) → health
    end
```

### ۴٫۲ جریان pending/error/retry فرانت

1. `click` → `setBusyScope(button)` (فقط همان کنترل) → `state='pending'`.
2. `api()`: موفق → `state='success'`; `ApiError`:
   - `status=0|503` → `outageBanner(true)` + کارت خطا نزدیک تریگر با `retry`؛ ورودی فرم دست‌نخورده.
   - `409 duplicate_message` → تلقی «ثبت‌شده» → `load()`.
   - `429` → پیام + `retryAfter`.
3. `retry` → همان تابع با همان بدنه/کلید (`pendingBatchToken`, `clientMessageId` بازتولید نمی‌شوند).
4. `AbortError` (`#stop`) → `state='cancelled'`، بدون خطا، بدون تغییر اسکرول.

### ۴٫۳ گالری: باز شدن + بارگذاری تصویر

`click .listing-open` → `showLightbox(images, index, card, opener)`: (۱) قاب با ارتفاع ثابت از `getCardThumbnails` پر می‌شود (بدون آبی/پرش)؛ (۲) `buildGallerySlides` اسلایدها را می‌سازد، هر اسلاید `shimmer` تا `img.decode()`؛ (۳) خطای تصویر → `.pd-slide-error` + دکمهٔ `retryMediaUrl` (بدون تأثیر روی متن جزئیات)؛ (۴) `loadLightboxDetails` موازی و مستقل؛ (۵) `Esc`/focus-trap/بازگشت focus به `opener`.

### ۴٫۴ «فایل بعدی» + retry

`click .next-property-btn` → `send(NEXT_PROPERTY_LABEL)` با `batch_token=pendingBatchToken` → `POST /messages` → سرور `batches_map[batch_token]` → همان یک کارت (بدون جست‌وجوی جدید). خطا: `pendingBatchToken` حفظ می‌شود، کارت فعلی می‌ماند، CTA خطا در دید؛ retry همان توکن را می‌فرستد؛ موفقیت ⇒ `pendingBatchToken=''`.

---

## ۵. شکست تسک‌ها

### A) بک‌اند/عملیات — P0

| ID | هدف | فایل‌ها/توابع | پذیرش | وابستگی | اندازه | اولویت |
|---|---|---|---|---|---|---|
| T-A1 | کاهش پنجرهٔ stop→start به ≤۱۰s | `deploy/release.py`: `_deploy_locked`، `stop_units(config, units=)`، `start_and_verify`، `CRITICAL_STOP_UNITS`؛ `scripts/test_feature_release.py` | `python scripts/test_feature_release.py` (۱۷ + ۵ تست جدید OK)؛ `grep -n "stop-\|install-\|start-" release.log` ترتیب جدید | — | M | P0 |
| T-A2 | پاسخ maintenance به‌جای ۵۰۲ خام | `deploy/nginx/advisor24.conf.example` + اعمال اپراتور | `curl -s -o- -w '%{http_code}' https://…/ai-chat/campaigns` با upstream خاموش ⇒ `503` + JSON + `Retry-After` | تأیید اپراتور | S | P0 |
| T-A3 | request-ID + لاگ ۶ مسیر + `error.request_id` | `core/web_observability.py` (جدید: `install_observability`, `error_response`)، `apps/web/main.py` (`operational_observability`، `private_data_headers`)، `ai_chat/web/ai_chat_app.py`، `ai_chat/web/ai_chat_routes.py` (`X-Error-Code` روی ۸ خطا) | `scripts/test_ai_chat_observability.py` روی هارنس سبک `ai_chat_app`: هدر `X-Request-ID` روی ۶ مسیر؛ بدنهٔ خطا شامل `error.code/request_id`؛ لاگ بدون شمارهٔ موبایل؛ `test_ai_chat.py` سبز بماند | — | M | P0 |
| T-A4 | رفع مسیر `share_cache.json` | `bot/share_api.py`: `_cache_path()`، لاگ یک‌باره | تست: با `RECEIPT_STORAGE_ROOT` موقت، `_save_cache()` موفق و ژورنال بدون `cache save failed`؛ `grep -c "\[SHARE\] cache save failed" journal` = ۰ در ۲۴h | — | S | P1 |
| T-A5 | `Permissions-Policy` + تأیید idempotency تماس | `apps/web/main.py`؛ `scripts/test_ai_chat_contact_route.py` (تست دو کلیک = یک رکورد + هدر) | تست واحد PASS؛ `curl -I /ai-chat` شامل `Permissions-Policy` | — | S | P1 |
| T-A6 | **بازبینی مسدودکننده:** وجود `candidate_properties` | `apps/web/central_customer_routes.py` (بازگردانی/تأیید تابع)، `apps/web/central_conversation.py:1274`، `ai_chat/web/ai_chat_routes.py:676` | `python -c "from apps.web.central_customer_routes import candidate_properties"` موفق؛ `python scripts/test_central_conversation_citywide.py` سبز (امروز ۳ خطا) | — | M | **P0** |
| T-A7 | C11: `match_note()` + `amenity_absent` (فلگ‌دار) | `ai_chat/web/ai_chat_routes.py:1703`؛ `core/property_engine/normalizer.py:242-266`؛ `core/filing_review.py:258-266`؛ `CARD_PUBLIC_FIELDS` | تست: کارت تک‌کارتی `content` یک‌خطی از فیلترهای تأییدشده دارد؛ با فلگ خاموش `amenity_absent` در پیلود نیست | T-A6 | M | P1 |

### B) فرانت هسته — P0/P1

| ID | هدف | فایل‌ها/توابع | پذیرش | وابستگی | اندازه | اولویت |
|---|---|---|---|---|---|---|
| T-B1 | مدل خطا + retry + حفظ ورودی | `ai-chat.js`: `api()` :5687، `AIChatApiError`، `withRetry`، `classifyError`، `send()` :5925 | `test_ai_chat_outage.py`: پس از ۵۰۳، مقادیر `#contact-name/#contact-mobile` بدون تغییر؛ دکمهٔ retry در DOM؛ `409 duplicate_message` ⇒ `load()` | T-A3 (برای `requestId`) | M | **P0** |
| T-B2 | خطا/خالی/رتری در پنل‌ها | `renderCampaignsPanel` :6903، `renderHistoryPanel` :6605، `renderChatHistory` :6998، `setTab` :6937 + `panelState()` | سه حالت متمایز (`[data-state=error|empty|ready]`)؛ retry داخل پنل و در دید (بدون اسکرول) | T-B1 | M | P1 |
| T-B3 | tri-state دسترسی استوری | `refreshStoryAccess` :126، `#profile-story` | `unknown` ⇒ `#profile-story[hidden]` و `#profile-status` خالی؛ `denied` ⇒ پیام بدون CTA اصلی | T-B1 | S | P1 |
| T-B4 | drawer تاریخچه a11y + پروفایل | `ai-chat.js` :6979-7114، `openContactDialog` :560، `maskPhone`؛ `ai_chat.html` :33 | `aria-expanded` همگام؛ focus اولیه داخل drawer؛ Esc؛ بازگشت focus؛ شماره ماسک در پنل | T-B1 | M | P1 |

### C) فرانت جریان/UX — P1/P2 (شروع پس از شواهد M1–M3)

| ID | هدف | فایل‌ها/توابع | پذیرش | وابستگی | اندازه | اولویت |
|---|---|---|---|---|---|---|
| T-C1 | state machine لودینگ + اسکرول + لایه‌بندی | `updateControls` :1118، `alignLatestQuestion` :1094، `bottom` :1085، `showToast` :622، `setBusyScope`، `anchorScroll`؛ CSS توکن‌های z/`--dock-h` | ≤۱ نشانهٔ pending؛ `scrollFreezeTop` حفظ؛ مستطیل toast ∩ stop = ∅ در ۷ viewport | T-B1 | M | P1 |
| T-C2 | خوش‌آمد + dock/tabbar | `createWelcomeBubble` :373، `createHero` :430، `ai_chat.html` :127-140، CSS `.tabbar`/`.composer-area` | ۴ CTA با ≤۱ اسکرول کوتاه در ۱۳۶۳×۹۳۶ و ۳۹۰×۸۴۴؛ هدف لمس ≥۴۴px؛ `#to-bottom` فقط وقتی خارج از دید | T-C1 | M | P1/P2 |
| T-C3 | کارت: CTA/فکت/امکانات | `renderPropertyCards` :4229، `cardSpecs` :1379، `cardAmenities` :2128، `buildGalleryAmenities` :2105، `buildYearSegment` :2249، `orderAmenities`/`amenityBadges` | ۱ Primary در هر کارت؛ برچسب «تصاویر و جزئیات»؛ «سال ساخت»/«سن بنا» جدا؛ ترتیب آسانسور/پارکینگ/انباری؛ نشان منفی فقط با `amenity_absent` | T-A7، T-C1 | L | P1/P2 |
| T-C4 | گالری به‌عنوان dialog دسترس‌پذیر | `showLightbox` :2609 (`imageLightbox.showModal()` در :2642)، `renderLightboxPhoto` :1931، `loadLightboxDetails` :2549، `buildGallerySlides` :1500؛ `ai_chat.html` :175 | AX tree: `role="dialog"` + `aria-modal="true"` صریح (رفتار بومی `showModal()` حفظ شود)؛ focus trap؛ Esc؛ بازگشت focus؛ zoom ≥۲× با بازنشانی؛ `#gallery-code` خالی/hidden | T-C1 | L | P1 |
| T-C5 | منطقه/بودجه | `renderRegionSelectorInto` :4702، `renderBudgetSelectorInto` :5015 + جست‌وجوی محلی نرمال‌شده | فیلتر ≤۱۰۰ms برای ۷۳ محله بدون درخواست شبکه؛ ارتفاع کنترل ≥۴۴px؛ min>max بدون کرش | T-C1 | M | P2 |
| T-C6 | کنتراست تم روشن + پایداری تم | CSS `:root` (P10/P06)؛ `applyTheme` :751 | نسبت‌های ≥۴٫۵:۱ روی توکن‌ها؛ انتخاب تم پس از refresh و «چت جدید» حفظ شود | T-C1 | S | P2 |

### D) آزمون/QA

| ID | هدف | فایل‌ها | پذیرش | وابستگی | اندازه | اولویت |
|---|---|---|---|---|---|---|
| T-D1 | تست واحد بک‌اند | `test_feature_release.py`، `test_ai_chat_observability.py`، `test_ai_chat_contact_route.py`، `test_share_cache.py` | همه سبز؛ بدون نیاز به DB واقعی | T-A1..A5 | M | P0 |
| T-D2 | Playwright UX | `scripts/test_ai_chat_ui_audit.py` | ۷ viewport × ۲ تم؛ هندسهٔ CTA/dock/toast؛ AX گالری؛ reduced-motion | T-C1..C6 | L | P1 |
| T-D3 | امنیت S03–S13 | `scripts/test_ai_chat_security.py` (fixture ساختگی، staging) | PASS/FAIL با شواهد؛ S10 به‌عنوان «پوشش‌دار» گزارش شود | T-A5 | L | P0/P1 |
| T-D4 | شبیه‌سازی قطعی + گزارش | اسکریپت توقف/شروع upstream روی staging + `docs/reports/audit-20261224/qa-report-fa.md` | M3: صفر ۵xx در پنجره؛ M1/M2 از `release.log`؛ همهٔ P0 سبز قبل از شروع P2 | T-A2, T-B1 | M | P0 |

---

## ۶. دانش مشترک (قواعد بین‌فایلی)

- **CSS:** همهٔ رنگ/فاصله/z-index از توکن‌های `:root` (بخش ۳٫۷)؛ هیچ رنگ hex جدید inline. تم = فقط `data-theme` روی `<html>`.
- **شکست‌ها (breakpoints):** ۳۲۰ / ۳۶۰ / ۳۹۰ / ۴۳۰ / ۷۶۸ / ۱۳۶۳ / 1920 — تست هندسی روی همین‌ها.
- **لایه‌ها:** header 30 < dock 40 < drawer 41 < toast 60 < stop 70؛ `<dialog>` بومی بالاتر از همه (top layer) — از z-index برای dialog استفاده نشود.
- **aria:** هر پیام خطا `role="alert"`؛ هر وضعیت `role="status"`؛ drawer `role="dialog"` + `aria-modal="true"` + `aria-expanded` روی `#history-open`؛ lightbox: `aria-modal` + `aria-labelledby="gallery-title"`؛ focus trap با `data-focus-trap`.
- **رویدادها:** `aichat:outage` (CustomEvent روی `document`، detail `{state, retryAfter}`) و `aichat:request-error` (detail `{code, status, requestId}`) — برای تست و لاگ فرانت؛ هیچ نام رویداد موجود تغییر نکند.
- **فیچر-فلگ UI:** کلاس روی ریشه `document.documentElement.classList.add('a24-audit-v1')` برای هر تغییر پرریسک ظاهری؛ CSS تغییرات جدید زیر `.a24-audit-v1` نوشته شود تا خاموش‌کردن با یک خط ممکن باشد. تغییرات سروری با env: `AI_CHAT_AMENITY_NEGATIVES`, `AI_CHAT_REQUEST_LOG=1`.
- **سبز نگه‌داشتن تست‌های موجود:** (۱) نام کلاس/آیدی موجود تغییر نکند؛ (۲) `api()` باید `Error` باشد (`instanceof Error` و `message` فارسی)؛ (۳) `#property-lightbox` باید `<dialog>` بماند و با `showModal()` باز شود (تست‌ها `?.open` را چک می‌کنند)؛ (۴) `pendingBatchToken` فقط در موفقیت پاک شود؛ (۵) `HEADERS` و CSP بدون تغییر؛ (۶) هر PR حداکثر ۳۰۰ خط JS و اجرای مجدد `test_ai_chat.py`, `test_ai_chat_contact_route.py`, `test_feature_release.py`, `test_central_customer.py`.

---

## ۷. وابستگی‌ها، ترتیب اجرا و اقلام نیازمند تأیید اپراتور

**ترتیب:** T-A1 ‖ T-A3 ‖ T-A4 ‖ T-A5 ‖ T-A6 (موازی، بک‌اند) → T-D1 → T-B1 → T-B2/T-B3/T-B4 ‖ T-A7 → T-C1 → T-C2..C6 (فقط پس از شواهد M1–M3) ‖ T-D2 → T-D3 ‖ T-D4.
T-A2 (nginx) مستقل است ولی انتشارش باید **جدا** از T-A1 باشد (R-3 در PRD).

**نیازمند تأیید کتبی اپراتور:** (۱) اعمال `error_page`/`location @maintenance` و `log_format` در `/etc/nginx` و `nginx -t && reload`؛ (۲) تغییر ترتیب `release.py` و پنجرهٔ انتشار آزمایشی؛ (۳) تنظیم `BOT_SHARE_CACHE_FILE` در env (جایگزین یا مکمل اصلاح پیش‌فرض)؛ (۴) متن سیاست حریم خصوصی/مسیر حذف داده (P05، بلاکر B-2)؛ (۵) فعال‌کردن `AI_CHAT_AMENITY_NEGATIVES` پس از نمونه‌گیری دادهٔ واقعی `options[]`.

**خارج از این افزایش (صریح):** `public_id` واقعی برای آگهی (G11 کامل)، نشان «بدون آسانسور» از دادهٔ تأییدشده، CSP بدون `unsafe-inline` (S02)، Lighthouse/CWV، تست دستگاه واقعی iOS/Android، بهینه‌سازی عمیق p50/p95 جست‌وجو، سیاست واترمارک (C06)، کاهش «N از N» در جست‌وجو.

---

## ۸. ریسک‌های فنی و مهار

| # | ریسک | مهار |
|---|---|---|
| ۱ | ترتیب جدید انتشار خودش قطعی بسازد | فقط feature-scope؛ `daemon-reload` هرگز unit وب را عوض نمی‌کند (`unit_templates` فقط ۳ تمپلیت)؛ گارد `services_touched`؛ پنجرهٔ آزمایشی + rollback اثبات‌شده؛ T-A1 و T-A2 جدا منتشر شوند |
| ۲ | rollback نیمه‌کاره پس از `install_units` | `backup()` قبل از `install_units` (اسنپ‌شات unit قدیمی)؛ `units_changed` پیش از نصب؛ `restore_units` → `atomic_switch(previous)` → `restore_runtime`؛ تست `test_install_failure_restores_units_without_web_outage` |
| ۳ | `candidate_properties` در این نسخهٔ کد **وجود ندارد** (ImportError در `ai_chat_routes.py:676` و `central_conversation.py:1274`) | T-A6 مسدودکنندهٔ P0: تأیید روی release تولید؛ تا رفع، هر تست جست‌وجو FAIL است و نباید با mock پنهان شود |
| ۴ | فایل ۷۲۰۰ خطی JS: برخورد نام و رگرسیون | پیشوند/نام‌های اختصاصی بخش ۳٫۸؛ ممنوعیت تغییر نام‌های موجود؛ PR‌های ≤۳۰۰ خط؛ فلگ کلاس ریشه |
| ۵ | شکستن تست‌های موجود (`.card-action-menu`, `.listing-jump`, `#property-lightbox` `<dialog>`/`open`) | فهرست ممنوعهٔ بخش ۳٫۸ + اجرای ۴ تست کلیدی در هر PR |
| ۶ | `X-Error-Code` و کلید `error` پاسخ را برای مصرف‌کننده‌های دیگر تغییر دهد | `detail` دست‌نخورده؛ `error` فقط کلید افزوده؛ هندلر فقط برای مسیرهای `/ai-chat*` |
| ۷ | لاگ کردن PII یا query string | فقط `method`، `route`، `status`، `ms`، `request_id`؛ هیچ `request.url` کاملی لاگ نمی‌شود؛ تست S11 |
| ۸ | `amenity_absent` معنای داده را عوض کند | فلگ پیش‌فرض خاموش؛ فقط گزینه‌های صریحاً `false/ندارد`؛ `amenity_items` دست‌نخورده؛ نمونه‌گیری داده پیش از فعال‌سازی |
| ۹ | توقف worker‌های ۳۰–۴۵ ثانیه‌ای پنجرهٔ قطعی را بزرگ کند | worker‌ها در گروه `NON_WEB` و **قبل** از توقف وب متوقف می‌شوند؛ گروه `CRITICAL` فقط `[WEB_UNIT, REPORTER_UNIT]` |
| ۱۰ | `share_cache` در dev محلی مسیر والد ناموجود بسازد | `mkdir(parents=True)` + زنجیرهٔ fallback + `.gitignore` موجود |
