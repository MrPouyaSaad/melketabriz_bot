# مرحله ۰۲-B و ۰۲-C — Advisor24 Tour Studio
شاخه feature/advisor24-tour-studio در melketabriz_bot-integrated. تغییرات قبلی کاربر حفظ شد.
هسته ai_chat/core/ai_chat_crm_tours.py برای VIDEO_TOUR و PANORAMA_360 مشترک است.
deploy/migrations/20261219_0001_ai_chat_crm_tours.sql افزایشی است. پیش از فعال‌سازی اجرا شود. بازگشت با برنامه قبلی و حفظ جدول و فایل‌ها.
ai_chat_crm_tours شامل UUID مستقل، مالک، سازمان، عنوان، کاور، زمان‌ها، پردازش، تأیید، انتشار و manifest مرتب است.
اتصال از جفت listing_source و listing_id مشتق می‌شود. استعلام کد، تخصیص تأییدشده و انتشار عمومی هنوز API ندارند.
هر ایستگاه UUID، نام، وضعیت، کاور و ویدیو با مدت و برش یا فریم‌های خام و پانوراما دارد. links با source/target و yaw/pitch.
ai_chat/web/ai_chat_tour_routes.py در ai_chat/web/ai_chat_crm_auth_app.py فقط در پنل مشاور ثبت شد.
مالک subject نشست و مرز سازمان manager_subject معتبر حساب فعال است. مجوز جدید مدیر یا سوپرادمین داده نشد.
GET و POST روی /api/advisor/tours برای فهرست و ساخت بدون ملک با request_id یکتا در محدوده مالک و سازمان.
GET /{id} و POST زیرمسیرهای draft، order، confirm و disable با revision. آرایه ارسالی کامل جایگزین می‌شود. تأیید مستقل و خصوصی است.
POST media و GET media/{key} و cover با مجوز. apps/web/private_media/tours/{id} خارج از StaticFiles. غیرفعال‌سازی فایل را حذف نمی‌کند.
D = ai_chat/panels/superadmin/tour-demo. capture.html/js/css و متن tour-demo.js اصلاح شدند. فقط capture و vendor لازم‌اند. رسانه نمونه منتشر نشد.
حفظ طراحی تأییدشدهٔ گوشی. ثبت JPEG خودکار با تراز و کنترل حرکت و نور و وضوح، حالت دستی صریح، نقشهٔ کروی تقریبی و بازیابی IndexedDB بر حسب مالک.
ai_chat/core/tour_jobs.py و ai_chat/core/tour_stitch.py با requirements-tour-stitch.txt. پردازش خارج درخواست در یک فرایند با محدودیت CPU و RAM.
POST /{id}/stitch و GET /{id}/stitch/{job} با scope مرحله ۰۱ فقط در صورت فعال بودن tour_stitch_enabled. یک زمان‌بند در یک نمونه API.
ورودی و وضعیت در پوشه خصوصی تور، داده اصلی حفظ می‌شود. در صورت قطع کار، ارسال مجدد همان درخواست. وضعیت job مرجع پیشرفت واقعی است.
OpenCV Detail با SIFT، تطبیق هندسی، باندل چرخشی sparse با FOV و k1، نگاشت کروی، تصحیح نور، درز وزنی و ترکیب چندباندی قطعه‌ای. بدون پر کردن حفره.
Photo Sphere Viewer و GyroscopePlugin موجود، تأیید و ذخیره و فضای جدید. حذف مودال پایان قبلی. بدهی حذف دمو و ورودی استاتیک تا ۰۶.
scripts/tour_camera_staging.py محیط موقت مستقل با دعوت خصوصی، نشست و SQLite جدا، بدون داده اصلی. مسیر /tour-test/scan-bc/ و انقضای سرویس ۲۰۲۶-۱۲-۲۱ حدود ۱۰:۲۹ UTC.
تست scripts/test_tour_camera.py و ۵ تست scripts/test_ai_chat_crm_tours.py موفق. تست scripts/test_tour_stitch.py مصنوعی ۲۸ تصویر ۲۷٫۲ ثانیه و رد پوشش ناقص.
scripts/test_tour_scan_http.py روی HTTPS با دوربین و حسگر مصنوعی، ۵۳ تصویر، توقف و reload، آپلود، پردازش، نمایش واقعی، ذخیره و بازگشایی موفق.
CPU سرور ۱۱۷٫۴۹ ثانیه زمان دوخت، ۳۷۱۲×۱۸۵۶، میانه خطای تطبیق ۰٫۰۰۸ درجه، اوج حافظه سرویس حدود ۳۲۰ MiB. پس از تست کنترل برداشت نقطه ناقص و انتخاب فضای قبلی افزوده شد.
محدودیت‌ها: فریم واقعی این مرحله، دقت لنز و رانش حسگر، اتاق کم‌بافت، چندفضایی و ترمیم روی گوشی تست نشده‌اند. نسخه نهایی فایل‌ها و ورود مجاز و ۴۰۳ بررسی شد.
قدم بعد دریافت نتیجه اسکن واقعی گوشی. بدون Production، اتصال آگهی، AI Chat یا توسعه ویدیو. هیچ کلید دسترسی در مخزن ذخیره نشود.
