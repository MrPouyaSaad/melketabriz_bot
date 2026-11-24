# Multi-recipient reporter deployment

این تغییر فقط دو جدول افزایشی اضافه می‌کند: `reporter_recipients` و
`reporter_recipient_deliveries`. رکوردهای `Owner`، `BaleOwnerIdentity` و
`reporter_delivery_logs` حذف یا بازنویسی نمی‌شوند؛ مقصد مالک قبلی همچنان از
مسیر سازگاری قبلی ارسال می‌شود و مقصدهای جدید جداگانه ثبت می‌شوند.

روی محیط تست/انتشار پس از تهیهٔ backup دیتابیس اجرا کنید:

```powershell
.\.venv\Scripts\python.exe scripts\migrate_reporter_recipients.py
```

در Ubuntu همان دستور را با مفسر محیط سرویس اجرا کنید. سپس فقط همان سرویس‌های
موجود web و `advisor24-reporter`/worker را طبق واحد systemd فعلی reload/restart
کنید؛ worker جدیدی ایجاد نکنید. در صورت خطا، نسخهٔ قبلی کد را برگردانید و جداول
افزایشی را نگه دارید (کد قدیمی آن‌ها را نمی‌خواند). حذف جدول‌ها در rollback
توصیه نمی‌شود و به دادهٔ تحویل آسیب می‌زند.
