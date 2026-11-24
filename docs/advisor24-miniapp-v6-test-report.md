# گزارش تست Advisor24 Mini App V6

تاریخ اجرای این گزارش: ۲۰۲۶-۱۱-۲۳، محیط محلی پروژه، Python 3.13.5 و venv پروژه.

## تست‌های موفق

### smoke اختصاصی V6

```text
python scripts/smoke_miniapp_v6.py
MINIAPP_V6_SMOKE: PASS
```

این smoke بدون network موارد زیر را بررسی می‌کند:

- محاسبه و اعتبارسنجی HMAC-SHA-256 برای `Bale.WebApp.initData` با توکن tenant.
- تطبیق `bale_user_id` با challenge صادرشده.
- یک‌بارمصرف بودن launch challenge؛ replay با ۴۰۱ رد شد.
- صدور cookie نشست HttpOnly و cookie CSRF.
- bootstrap بعد از ارزیابی RBAC.
- fallback یک‌بارمصرف برای client بدون initData.
- CSP مربوط به iframe Bale و نبودن `X-Frame-Options` روی shell Mini App.

### رگرسیون مدیریت V5

```text
python -m unittest scripts.smoke_management_v5 -v
Ran 4 tests ... OK
```

موارد پوشش‌داده‌شده: visibility بر اساس permission، منوی مالک، snapshot واقعی job و اولویت entityها در فهرست برنامه‌ها.

### رگرسیون route انتشار

```text
python scripts/smoke_publishing_routes.py
PUBLISHING_ROUTES_SMOKE: PASS
```

محدوده: scope مالک/ادمین، رد cross-tenant و پنل RTL انتشار.

### بررسی ایستا

- `py_compile` برای `core/miniapp.py`، `apps/web/miniapp_routes.py`، `bot/keyboards.py` و `bot/flows/management.py`: موفق.
- `node --check apps/web/static/js/miniapp.js`: موفق.
- بررسی Problems برای چهار فایل Python: خطایی گزارش نشد.

## هشدار تست

تست قدیمی `smoke_management_v5` در پایان روی ویندوز هنگام پاک‌سازی فایل SQLite موقت، یک `PermissionError: WinError 32` چاپ کرد؛ خود unittest با ۴ تست موفق تمام شد و این هشدار در منطق Mini App یا assertionها نبود.

## تست‌های انجام‌نشده

- اجرای UI داخل client واقعی Bale و بررسی visual در iframe واقعی، چون صفحهٔ shared و credential مربوط در اختیار این اجرای محلی نبود.
- ارسال یا انتشار واقعی عمداً اجرا نشد.
- تست بار و rate limit اختصاصی Mini App در این patch انجام نشد.

## بررسی launch محلی در ۲۳ نوامبر ۲۰۲۶

- فرآیند وب قدیمی در `11:13` اجرا شده بود؛ فایل routeهای V6 بعداً تغییر کرده بود. OpenAPI زنده هیچ مسیر `/miniapp` نداشت و `GET /miniapp/links` با ۴۰۴ پاسخ می‌داد، در حالی که staticهای جدید ۲۰۰ بودند. وب‌سرور با کد فعلی restart شد.
- بعد از restart، OpenAPI زنده ۷ مسیر `/api/miniapp` را نشان داد؛ `GET /miniapp/links` و `GET /miniapp/publishing` هر دو ۲۰۰، و JS/CSS هر دو ۲۰۰ شدند.
- `APP_BASE_URL` واقعی محیط محلی `http://127.0.0.1:8000` است؛ بنابراین URL تولیدشده loopback است، نه LAN و نه HTTPS عمومی. این آدرس از Bale روی دستگاه/شبکهٔ بیرونی قابل دسترسی نیست و علت اصلی باز نشدن launch است.
- flow واقعی `miniapp_button` با token چاپ‌نشده بررسی شد: host برابر `127.0.0.1`، مسیر `/miniapp/links`، payload دارای `web_app.url` و serialization SDK صحیح بود. session live با launch challenge یک‌بارمصرف fallback، status `200` و هر دو cookie صادر شد.
- `MINIAPP_BASE_URL` به‌عنوان override مستقل اضافه شد تا tunnel HTTPS فقط URL Mini App را تغییر دهد و `APP_BASE_URL` پنل دست‌نخورده بماند.
