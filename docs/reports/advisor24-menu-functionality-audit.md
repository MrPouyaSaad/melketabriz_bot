# ممیزی کامل قابلیت منو و routing بات Advisor24

## دامنه و روش

این گزارش فقط از کد checkout حاضر استخراج شده است. مسیر dispatch در [bot/handler.py](../../bot/handler.py)، ساخت Reply/Inline keyboard در [bot/keyboards.py](../../bot/keyboards.py)، callback map در [bot/callbacks.py](../../bot/callbacks.py)، و مدیریت مالک/ادمین در [bot/flows/management.py](../../bot/flows/management.py) بررسی شد. منطق مجوز از [core/management_access.py](../../core/management_access.py) و سرویس مشترک از [core/management_service.py](../../core/management_service.py) خوانده شد. هیچ پیام واقعی Bale، deploy، migration یا تغییر سورس در این ممیزی انجام نشد.

فرمت routing در جدول‌ها چنین است: **برچسب → update/callback → dispatcher → handler → مجوز/شرط → سرویس → پاسخ**.

## شمارش قابل اتکا

| شاخص | مقدار/تعریف |
|---|---|
| منوی اصلی Reply مشتری | ۵ دکمهٔ فعال از allow-list پیکربندی فعلی: بازدید، جست‌وجو، کد، مشاور، شروع دوباره |
| گزینهٔ سطح اول مشروط | `🛠 مدیریت بات` برای مالک/ادمین مجاز |
| میان‌برهای مالک | `📊 آمار بات` و `⚙️ تنظیمات من`؛ فقط مالک تأییدشده |
| زیرمنوی مدیریت بات | ۷ ماژول ثابت در `MODULES` |
| permissionهای واقعی | ۱۸ کلید در [core/management_access.py](../../core/management_access.py) |
| عمل‌های ایستای فهرست‌شده در جدول routing | ۹۶ ردیف (با گروه‌بندی برخی برچسب‌های هم‌رفتار؛ بدون ردیف‌های تکرارشوندهٔ داده‌محور) |
| عمل‌های داده‌محور | به تعداد کد/ادمین/مقصد/لینک/job؛ بنابراین سقف ثابتی در source ندارد |
| قابلیت‌های عمداً مخفی | ۲ smart tool: مقایسه و کاتالوگ PDF |
| مسیرهای backend بدون دکمهٔ فعال | ثبت ملک برای فروش، ورودی اجاره/هر نوع ملک، `cs_*` و probe keyboardها |

«۹۶» شمارش ردیف‌های جدول routing این سند است؛ بعضی ردیف‌ها چند برچسب هم‌رفتار را برای خوانایی کنار هم آورده‌اند و ردیف‌های تکرارشوندهٔ `code`، `id`، `title` و job جداگانه شمارش نشده‌اند.

## permissionهای واقعی

```text
analytics.view
requests.view
requests.manage
links.create
links.view
links.manage
publishing.view
publishing.create
publishing.edit
publishing.cancel
destinations.view
destinations.create
destinations.verify
destinations.manage
settings.view
settings.edit
admins.view
admins.manage
```

مالک فعال همهٔ این کلیدها را دارد. ادمین delegated فقط grants فعال خود را دارد و `admins.manage` برای او قابل اعطا نیست. کاربر عادی، ادمین disabled/revoked و tenant غیرفعال fail-closed هستند.

## جدول کامل منوها و عملیات

| منوی اصلی | زیرمنو | گزینه | کاربر مجاز | مجوز | Handler/مسیر واقعی | وضعیت | توضیحات |
|---|---|---|---|---|---|---|---|
| مشتری | ریشه | 📅 درخواست بازدید | مشتری | ندارد | `handle_message` → [bot/flows/visit.py](../../bot/flows/visit.py):`start` | ✅ | آغاز انتخاب ملک/کد و lead |
| مشتری | ریشه | 🔍 با بودجه‌ام چی بخرم؟ | مشتری | ندارد | `handle_message` → [bot/flows/search.py](../../bot/flows/search.py):`start_budget_search` | ✅ | wizard جست‌وجوی خرید |
| مشتری | ریشه | 🔢 جستجو با کد | مشتری | ندارد | `handle_message` → [bot/flows/code.py](../../bot/flows/code.py):`handle` | ✅ | کد ۳–۳۲ رقمی؛ dedupe و ارسال مستقل |
| مشتری | ریشه | 📞 صحبت با مشاور | مشتری | ندارد | `handle_message` → [bot/flows/handoff.py](../../bot/flows/handoff.py):`start` | ✅ | دفتر، جلسه رایگان و تماس مستقیم |
| مشتری | ریشه | 🔄 شروع دوباره | همهٔ کاربران خصوصی | ندارد | `handle_message` → reset/start | ✅ | state پاک و main reply |
| مشتری | ریشه | 🏷️ ثبت ملک برای فروش | مشتری | ندارد | branch مربوط به sale در handler → [bot/flows/sale.py](../../bot/flows/sale.py) | ❌ | در allow-list فعلی main menu نیست |
| مشتری | ریشه | 🧰 ابزارهای هوشمند | مشتری | feature gate | `smart_tools_visible()` | 🔒 | `SMART_TOOLS_MENU_VISIBLE=False`؛ دکمه ساخته نمی‌شود |
| مشتری | smart | ⚖️ مقایسه دو ملک | مشتری | feature flags | [bot/flows/comparison.py](../../bot/flows/comparison.py) و callback gate | 🔒 | source باقی است؛ stale callback پیام عدم دسترسی می‌گیرد |
| مشتری | smart | 📄 کاتالوگ PDF | مشتری | feature flags | [bot/flows/catalog.py](../../bot/flows/catalog.py) و `send_document` | 🔒 | سند PDF است، نه album؛ مستقیم قابل نمایش نیست |
| مشتری | search | 🛒 خرید | مشتری | ندارد | `handle_wizard` → `ask_ptype` | ✅ | تنها trade فعال در config فعلی |
| مشتری | search | 🔑 رهن/اجاره | مشتری | ندارد | متن در `TEXTS`؛ mapping فعال ندارد | ❌ | در `trade_kb` جاری نمایش داده نمی‌شود |
| مشتری | search | 🏢 آپارتمان | مشتری | ندارد | `handle_wizard` → search state | ✅ | ptype فعال |
| مشتری | search | 🏠 خانه، حیاط، ویلایی | مشتری | ندارد | `handle_wizard` → search state | ✅ | ptype فعال |
| مشتری | search | 🏪 مغازه | مشتری | ندارد | `handle_wizard` → search state | ✅ | ptype فعال |
| مشتری | search | هر نوع ملک | مشتری | ندارد | fallback text/label | ⚠️ | source label هست، دکمهٔ فعال ندارد |
| مشتری | area | تأیید مناطق | مشتری | ندارد | `handle_area_pick` | ✅ | reply/inline ترکیبی |
| مشتری | area | همه مناطق | مشتری | ندارد | `grp_skip`/state area | ✅ | انتخاب همه |
| مشتری | area | پاک کردن انتخاب‌ها | مشتری | ندارد | `grp_clear`/`ar_clear` | ✅ | reset selection |
| مشتری | area | برگشت به مرحله قبل | مشتری | ندارد | `grp_back`/`ar_back_groups` | ✅ | state قبلی |
| مشتری | area | 🏠 منوی اصلی | مشتری | ندارد | `main_reply` | ✅ | خروج از wizard |
| مشتری | search summary | 🚀 شروع جستجو | مشتری | ندارد | `do_search` → shared send | ✅ | ارسال batch نتیجه |
| مشتری | search summary | 🔄 از اول | مشتری | ندارد | reset wizard | ✅ | شروع دوباره search |
| مشتری | search summary | ⬅️ برگشت | مشتری | ندارد | back state | ✅ | مرحله قبلی |
| مشتری | sending | 👍 ادامه بده | مشتری | ندارد | callback `continue_yes` | ✅ | ادامهٔ ارسال نتایج |
| مشتری | sending | ✋ کافیه | مشتری | ندارد | callback `continue_no` | ✅ | توقف ارسال |
| مشتری | sending | 🛑 لغو ارسال | مشتری | ندارد | cancel branch | ✅ | قطع session |
| مشتری | results | 📅 درخواست بازدید | مشتری | ندارد | callback `visit_<code>` | ✅ | ورود به visit flow |
| مشتری | results | 🔍 جستجوی جدید | مشتری | ندارد | `btn_new_search` | ✅ | search reset |
| مشتری | card | ❤️ خوشم اومد | مشتری | ندارد | callback `like_<code>` | ✅ | ثبت علاقه |
| مشتری | card | 👎 نه | مشتری | ندارد | callback `dis_<code>` | ✅ | سپس علت dr1–dr4 |
| مشتری | card | 📸 ساخت استوری | مشتری | `story_builder` | callback `story_<code>` → [bot/flows/story.py](../../bot/flows/story.py) | ⚠️ | فقط در صورت feature فعال |
| مشتری | card | 📞 تماس مشاور | مشتری | ندارد | callback `adv_<code>` | ✅ | handoff/شماره |
| مشتری | visit | 📋 از آگهی‌های دیده‌شده | مشتری | ندارد | [bot/flows/visit.py](../../bot/flows/visit.py):`start` | ✅ | لیست املاک دیده‌شده |
| مشتری | visit | 🔢 مستقیم با کد | مشتری | ندارد | visit code branch | ✅ | حداکثر ۱۰ کد |
| مشتری | visit | ⏭ فعلاً نه | مشتری | ندارد | `vskip`/`vm_skip` | ✅ | خروج از visit |
| مشتری | visit | ✅ تایید انتخاب | مشتری | ندارد | `vm_done` | ✅ | ثبت املاک انتخابی |
| مشتری | visit | 📋 انتخاب‌شده‌ها | مشتری | ندارد | `vm_show` | ✅ | نمایش selection |
| مشتری | visit | 🗑 پاک کردن | مشتری | ندارد | `vm_clear` | ✅ | پاک‌کردن selection |
| مشتری | lead | ✅ همین شماره | مشتری | ندارد | visit/handoff phone stage | ✅ | تأیید phone |
| مشتری | lead | ✏️ شماره دیگه | مشتری | ندارد | phone input stage | ✅ | ورود شماره جدید |
| مشتری | lead | ✅ همین نام | مشتری | ندارد | name stage | ✅ | تأیید نام |
| مشتری | lead | ✏️ نام دیگه | مشتری | ندارد | name input stage | ✅ | ورود نام جدید |
| مشتری | lead | ✅ ثبت و ارسال | مشتری | ندارد | lead save/notify admins | ✅ | ارسال درخواست |
| مشتری | lead | ✏️ ویرایش توضیحات | مشتری | ندارد | note stage | ✅ | برگشت به note |
| مشتری | handoff | 📍 لوکیشن دفتر | مشتری | ندارد | [bot/flows/handoff.py](../../bot/flows/handoff.py):`start` | ✅ | محتوای دفتر |
| مشتری | handoff | 🎁 جلسه رایگان مشاوره | مشتری | ندارد | handoff lead | ✅ | phone confirmation |
| مشتری | handoff | 📞 تماس مستقیم | مشتری | ندارد | direct phone | ✅ | کپی شماره/بازگشت |
| مدیریت | ریشه | 🛠 مدیریت بات | owner/admin مجاز | حداقل یک module permission | [bot/flows/management.py](../../bot/flows/management.py):`handle`/`show` | ✅ | نرمال‌سازی فارسی و ثبت قبل از fallback |
| مدیریت | مدیریت ادمین‌ها | فهرست ادمین‌ها | owner/ادمین مجاز | `admins.view` | `show('admins')` | ✅ | رکورد، status و grants |
| مدیریت | مدیریت ادمین‌ها | دعوت ادمین | فقط مالک/`admins.manage` | `admins.manage` | `admin.start` → access.invite | ✅ | شناسه Bale و challenge `/accept_admin` |
| مدیریت | مدیریت ادمین‌ها | تغییر مجوزهای <id> | owner | `admins.manage` | `admin.grants`/`admin.save` | ✅ | `admins.manage` قابل اعطا نیست |
| مدیریت | مدیریت ادمین‌ها | تأیید مجوزهای انتخاب‌شده | owner | `admins.manage` | `admin.save` → change_admin | ✅ | audit و version check |
| مدیریت | مدیریت ادمین‌ها | لغو دسترسی <id> | owner | `admins.manage` | confirm → `admin.change disable` | ✅ | مالک حذف نمی‌شود؛ soft disable |
| مدیریت | کانال‌ها و گروه‌ها | راهنمای اتصال | owner/admin | `destinations.view` | `destination.help` | ✅ | username/link عمومی؛ /connect گروه خصوصی |
| مدیریت | کانال‌ها و گروه‌ها | افزودن کانال یا گروه | owner/admin | `destinations.create` | `destination.start` → `destinations.resolve` | ✅ | بدون subscription؛ pending تا اثبات کنترل |
| مدیریت | کانال‌ها و گروه‌ها | اتصال از گروه خصوصی | owner/admin | `destinations.create` | `destination.challenge` → `mg:` token → `/connect` | ⚠️ | فقط group/supergroup؛ کانال خصوصی محدود |
| مدیریت | کانال‌ها و گروه‌ها | بررسی مجدد <title> | owner/admin | `destinations.verify` | `destination.recheck` | ✅ | API membership/admin/can_post |
| مدیریت | کانال‌ها و گروه‌ها | تأیید و ذخیره <title> | owner/admin | `destinations.manage` | confirm → destination action | ✅ | فقط verified/eligible |
| مدیریت | کانال‌ها و گروه‌ها | تغییر عنوان <title> | owner/admin | `destinations.manage` | destination action rename | ✅ | رکورد حفظ می‌شود |
| مدیریت | کانال‌ها و گروه‌ها | حذف اتصال <title> | owner/admin | `destinations.manage` | destination action disable/remove | ✅ | soft removal/ledger preserved |
| مدیریت | ارسال زمان‌دار | ارسال با کد آگهی | owner/admin | `publishing.create` | `job.mode.codes` → `select_for_publishing` | ✅ | حداکثر ۱۰۰ کد ورودی |
| مدیریت | ارسال زمان‌دار | ارسال با فیلتر | owner/admin | `publishing.create` | `job.mode.filter` → `select_for_publishing` | ✅ | فیلترهای V4 در source |
| مدیریت | ارسال زمان‌دار | ارسال با لینک | owner/admin | `publishing.create` | `job.mode.link` → `select_for_publishing` | ✅ | لینک Bale با start کوتاه |
| مدیریت | ارسال زمان‌دار | نوع معامله/ملک/مناطق | owner/admin | `publishing.create` | `job.filter.menu` | ✅ | فیلترهای پایه |
| مدیریت | ارسال زمان‌دار | قیمت/متراژ/اتاق/طبقه | owner/admin | `publishing.create` | `job.filter.menu` | ✅ | min/max |
| مدیریت | ارسال زمان‌دار | کل طبقات/واحد/ساخت/سند | owner/admin | `publishing.create` | `job.filter.menu` | ✅ | مقادیر نامعلوم بدون evidence فرض نمی‌شوند |
| مدیریت | ارسال زمان‌دار | آسانسور/پارکینگ/انباری/تأسیسات | owner/admin | `publishing.create` | `job.filter.menu` | ✅ | فیلترهای boolean/نوعی |
| مدیریت | ارسال زمان‌دار | لوکس/اکازیون/فوری | owner/admin | `publishing.create` | `job.filter.menu` | ✅ | flagها |
| مدیریت | ارسال زمان‌دار | تعداد آگهی ۱ تا ۱۰۰ | owner/admin | `publishing.create` | `job.filter.menu` | ✅ | سقف backend=100 |
| مدیریت | ارسال زمان‌دار | پاک‌کردن فیلترها | owner/admin | `publishing.create` | `job.filter.clear` | ✅ | reset |
| مدیریت | ارسال زمان‌دار | بررسی نتایج | owner/admin | `publishing.create` | `job.filter.preview` | ✅ | missing/invalid گزارش می‌شود |
| مدیریت | ارسال زمان‌دار | تأیید انتخاب و تعیین مقصد | owner/admin | `publishing.create` | `job.select` | ✅ | فقط destinationهای eligible |
| مدیریت | ارسال زمان‌دار | اصلاح انتخاب | owner/admin | `publishing.create` | `job.select.edit` | ✅ | برگشت به selection |
| مدیریت | ارسال زمان‌دار | فاصلهٔ ۲/۵/۱۰ دقیقه | owner/admin | `publishing.create` | interval parser/scheduler | ✅ | حداقل spacing دو ثانیه |
| مدیریت | ارسال زمان‌دار | یک‌بار/روزانه/هفتگی | owner/admin | `publishing.create` | `calculate_next_run` | ✅ | timezone Asia/Tehran |
| مدیریت | ارسال زمان‌دار | پیش‌نمایش | owner/admin | `publishing.create` | `job.preview` | ✅ | هنوز persist نهایی نشده |
| مدیریت | ارسال زمان‌دار | تأیید نهایی زمان‌بندی | owner/admin | `publishing.create` + subscription | `job.confirm` → `create_job` | ✅ | entitlement در ایجاد/اجرا اعمال می‌شود |
| مدیریت | برنامه‌های من | برنامه‌های من | owner/admin | `publishing.view` | `job.list` → `show('publishing_jobs')` | ⚠️ | snapshot برای این module jobs را پر نمی‌کند؛ فهرست بات می‌تواند خالی باشد |
| مدیریت | برنامه‌های من | جزئیات برنامه | owner/admin | `publishing.view` | `job.detail` | ⚠️ | به ردیف داده‌محور وابسته است |
| مدیریت | برنامه‌های من | توقف / ادامه | owner/admin | `publishing.edit` | `job.pause`/`job.resume` | ⚠️ | backend دارد؛ list bug دسترسی UI را محدود می‌کند |
| مدیریت | برنامه‌های من | تکرار خطاهای قطعی | owner/admin | `publishing.edit` | `job.retry` | ⚠️ | outcome نامشخص خودکار retry نمی‌شود |
| مدیریت | برنامه‌های من | لغو | owner/admin | `publishing.cancel` | `job.cancel` | ⚠️ | backend دارد؛ نیازمند ردیف job |
| مدیریت | لینک‌ساز | ساخت لینک جدید | owner/admin | `links.create` | `link.start` → `prepare_link_cache` → `create_code_link` | ✅ | code mode در بات |
| مدیریت | لینک‌ساز | کدهای چندگانه | owner/admin | `links.create` | `parse_codes` | ✅ | comma/space/newline/semicolon و dedupe order |
| مدیریت | لینک‌ساز | لینک‌های من | owner/admin | `links.view` | `show('links')` | ✅ | حداکثر ۱۵ ردیف در بات |
| مدیریت | لینک‌ساز | غیرفعال‌کردن <title> | owner/admin | `links.manage` | `link.disable` | ✅ | create به‌تنهایی کافی نیست |
| مدیریت | لینک‌ساز | خروجی | owner/admin | `links.create` | `bale_link` | ✅ | `https://ble.ir/<bot_username>?start=<short_id>` |
| مدیریت | آمار بات | نمایش آمار | owner/admin | `analytics.view` | `show('analytics')` | ✅ | پاسخ JSON؛ پنل دادهٔ بیشتری دارد |
| مدیریت | درخواست‌های مشتریان | فهرست | owner/admin | `requests.view` | `show('requests')` | ⚠️ | private-only و داده‌محور |
| مدیریت | درخواست‌های مشتریان | ثبت اقدام درخواست <id> | owner/admin | `requests.manage` | `request.note` | ⚠️ | یادداشت متنی |
| مدیریت | تنظیمات بات | نمایش تنظیمات | owner/admin | `settings.view` | `show('settings')` | ✅ | نام/تلفن/پیکربندی |
| مدیریت | تنظیمات بات | تغییر نام و تلفن | owner/admin | `settings.edit` | `settings.start`/`settings.save` | ✅ | ورودی دومرحله‌ای |
| مدیریت | همهٔ صفحات | بازگشت | owner/admin | module جاری | callback `mg:back` | ✅ | به منوی مدیریت |
| مدیریت | همهٔ صفحات | لغو عملیات و بازگشت به مشتری | owner/admin | session check | `mg:exit` | ✅ | بازگشت بدون افشای داده |
| مالک | میان‌بر | 📊 آمار بات | مالک تأییدشده | owner verified | branch مستقیم `handle_message` | ✅ | آمار مالک |
| مالک | میان‌بر | ⚙️ تنظیمات من | مالک تأییدشده | owner verified | branch مستقیم `handle_message` | ✅ | نام/شمارهٔ مشاور |

## زمان‌بندی V4، entitlement و delivery

- کد: parser مدیریت تا ۱۰۰ کد را برای job می‌پذیرد؛ هسته [core/publishing.py](../../core/publishing.py) selection را دوباره از source انجام می‌دهد و `missing`/`invalid` را جدا می‌کند.
- فیلتر: نوع معامله، نوع ملک، مناطق، بازه‌های قیمت/متراژ/اتاق/طبقه/کل طبقات/واحد، ساخت، سند، آسانسور، پارکینگ، انباری، تأسیسات، لوکس، اکازیون، فوری و limit ۱ تا ۱۰۰.
- لینک: لینک cache شدهٔ Bale با `start=<short_id>`؛ لینک advisor24.ir تولید نمی‌شود.
- مقصد: فقط رکورد enabled+verified با `can_post` و proof کنترل در job انتخاب می‌شود.
- `core.publishing.access_reason` اشتراک فعال، feature `scheduled_channel_publishing`، مالکیت tenant و `publishing.create` را در ایجاد/اجرای job بررسی می‌کند. ثبت/verify مقصد در [core/destinations.py](../../core/destinations.py) subscription نمی‌خواهد.
- scheduler durable در `process_due_jobs` ledger تحویل و outcome نامشخص را نگه می‌دارد و property را به sender مشترک [bot/send.py](../../bot/send.py) می‌دهد؛ sender برای ۰/۱/۲–۱۰ عکس به‌ترتیب متن/یک photo/یک media group عمل می‌کند.

## لینک‌ساز: بات در برابر پنل

| قابلیت | داخل Bale | پنل وب |
|---|---|---|
| کدهای چندگانه و dedupe | ✅ | ✅ |
| لینک واقعی Bale | ✅ | ✅ |
| filter-based link | ❌ در flow بات مشاهده نشد | ✅ در `/panel/link-builder` |
| تاریخچه/ویرایش/retry | list و deactivate محدود | ✅ routeهای GET/POST/PUT/deactivate/retry |
| analytics لینک | ❌ | ✅ entry/unique/success/visit |
| tenant/bot ownership | ✅ access service | ✅ owner/superadmin + همان cache |
| expiration | backend/panel | ✅ UI پنل؛ گزینهٔ جدا در بات دیده نشد |

## مقصدها و رویدادهای Bale

۱. مالک/ادمین مجاز `کانال‌ها و گروه‌ها` را باز می‌کند.
۲. username عمومی یا لینک `https://ble.ir/...` وارد می‌شود؛ numeric/private invite در `normalize_public` رد می‌شود.
۳. `inspect_destination` هویت بات، نوع chat، عضویت، admin بودن، مجوز ارسال و creator/admin control را بررسی می‌کند.
۴. رکورد تا proof کامل `disabled`/`pending` می‌ماند؛ فعال‌سازی بدون verification انجام نمی‌شود.
۵. `/connect` فقط برای group/supergroup و challenge یک‌بارمصرف است؛ private channel در source پشتیبانی کامل ندارد.
۶. در [bot/handler.py](../../bot/handler.py)، رویدادهای non-private، service، `new_chat_members` و `left_chat_member` پیش از customer fallback کنار گذاشته می‌شوند؛ event عضویت نباید پیام «دقیق متوجه نشدم» تولید کند.

## routing درست و مشکلات اولویت‌دار

### کنترل‌های درست

- `management.handle` قبل از customer handler ثبت شده است.
- `is_management_entry` نرمال‌سازی NFKC، حروف عربی/فارسی و whitespace را انجام می‌دهد.
- تمام callbackهای `mg:` tenant/actor/permission را دوباره بررسی می‌کنند.
- challengeهای ادمین و اتصال یک‌بارمصرف و محدود به actor/tenant هستند.
- smart callbackها قبل از dispatch با gate مخفی‌بودن کنترل می‌شوند.
- customer fallback فقط private human message را می‌بیند، نه eventهای گروه/کانال.

### مشکلات اثبات‌شده

| اولویت | مشکل | اثر |
|---|---|---|
| P0 | `job.list` به `show('publishing_jobs')` می‌رود، ولی `core/management_service.snapshot` فقط برای module تهی یا `publishing` jobs را پر می‌کند. | فهرست job و دکمه‌های pause/resume/cancel ممکن است در بات دیده نشوند؛ پنل/backend مسیر دارند. |
| P1 | `menu_sale` در branch handler هست اما config allow-list آن را حذف می‌کند. | ثبت ملک از منوی فعلی unreachable است. |
| P1 | `🔑 رهن/اجاره` و «هر نوع ملک» در متن/کد وجود دارند ولی گزینهٔ فعال و mapping کامل ندارند. | UI واقعی با متن‌های موجود ناهمسان است. |
| P1 | `cs_*` و `probe_*` keyboard builders call-site ندارند و state `cs_step` را unused اعلام می‌کند. | requirement/probe مشتری از UI قابل دسترسی نیست. |
| P2 | لینک‌ساز بات فقط code/list/deactivate است؛ filter/history/analytics پنل به بات منتقل نشده است. | parity کامل بین بات و پنل وجود ندارد. |
| P2 | private channel connection در `normalize_public` پشتیبانی کامل ندارد. | برای کانال خصوصی به روش اثبات پشتیبانی‌شده نیاز است. |

## قابلیت‌های پنهان و stale callback

`SMART_TOOLS_MENU_VISIBLE=False` در [bot/smart_tools.py](../../bot/smart_tools.py) باعث می‌شود ابزارها به `main_reply` اضافه نشوند. متن قدیمی `📄 کاتالوگ PDF` یا `⚖️ مقایسه دو ملک` state را پاک و پیام unavailable می‌دهد؛ callbackهای `comparison_` و `catalog_` نیز gate می‌شوند. source و داده حذف نشده‌اند و این دو قابلیت فعال محسوب نمی‌شوند.

## نقش‌ها و جداسازی مالکیت

- مالک بات با `BaleOwnerIdentity` و `tenant.config.bale_owner_id` احراز می‌شود و همهٔ permissionها را دارد.
- ادمین Bale رکورد `BotAdministrator` فعال، شناسهٔ معتبر Bale و grants مستقل دارد؛ invitation با `/accept_admin` و audit ذخیره می‌شود.
- bind پنل، حساب پنل را به رکورد ادمین متصل می‌کند؛ مالکیت بات و superadmin پلتفرم یکی نیست.
- superadmin فقط routeهای `/admin/*` پنل وب را می‌بیند و نقش مستقلی در منوی Bale ندارد.

## نتیجهٔ ممیزی

کد حاضر یک منوی مشتری پنج‌گزینه‌ای، یک ورودی مدیریت با هفت ماژول RBAC، و یک شاخهٔ فروش جداگانه برای profile فروش دارد. مدیریت ادمین، مقصد، لینک، تنظیمات و ایجاد job مسیرهای اصلی عملیاتی‌اند؛ فهرست jobهای بات به نقص snapshot وابسته است. smart tools عمداً پنهان‌اند. پنل وب قابلیت‌های بیشتری از بات، به‌خصوص link filter/history/analytics و عملیات publishing، expose می‌کند. این نتیجه source-level است و اثبات رفتار live Bale نیست.
