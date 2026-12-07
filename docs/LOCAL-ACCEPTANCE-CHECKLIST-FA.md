# چک‌لیست پذیرش محلی MEHR AI STUDIO — گزارش روزانه

این آزمون فقط برای Windows/PowerShell و اجرای محلی است. هیچ مرحله‌ای نیازمند انتشار عمومی یا ارسال داده به سرویس بیرونی نیست. گزینه AI در UI پیش‌فرض خاموش است.

## ۱. همگام‌سازی بدون حذف تغییرات محلی

\`\`\`powershell
cd C:\MEHR-AI-STUDIO
git status --short --branch
\`\`\`

اگر فایل تغییریافته یا untracked وجود دارد، قبل از تعویض branch آن را بررسی و نگهداری کنید؛ از \`git reset --hard\` استفاده نکنید.

\`\`\`powershell
git fetch origin
git switch verify/local-construction-report-web-ui
git pull --ff-only origin verify/local-construction-report-web-ui
\`\`\`

## ۲. نصب وابستگی‌ها

\`\`\`powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m pytest -q
\`\`\`

انتظار: Ruff بدون خطا و تمام تست‌ها سبز. اگر نتیجه متفاوت بود، خروجی کامل را نگه دارید و قبل از ادامه گزارش کنید.

## ۳. تعیین مسیر دیتابیس محلی و اجرای UI

\`\`\`powershell
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\MEHR-AI-STUDIO" | Out-Null
$env:MEHR_SITE_REPORT_DB = "$env:LOCALAPPDATA\MEHR-AI-STUDIO\site-reports.sqlite3"
.\.venv\Scripts\mehr-ai-studio-site.exe
\`\`\`

در همان رایانه مرورگر را باز کنید:

\`http://127.0.0.1:8765\`

## ۴. آزمون کارکردی

1. نام پروژه آزمایشی، تاریخ، محل، مسئول و حداقل یک فعالیت را وارد کنید.
2. گزینه «بازنویسی اختیاری با هوش مصنوعی» را خاموش نگه دارید.
3. «تولید گزارش» را بزنید؛ خروجی باید فارسی و Markdown باشد.
4. کپی گزارش و ذخیره فایل Markdown را امتحان کنید.
5. بخش «سوابق گزارش‌های ذخیره‌شده» باید گزارش جدید را نشان دهد.
6. گزارش ذخیره‌شده را از تاریخچه باز کنید و متن آن را با خروجی اولیه مقایسه کنید.

## ۵. آزمون ماندگاری و مرز شبکه

- سرور را با Ctrl+C متوقف و دوباره اجرا کنید.
- همان صفحه را باز کنید؛ گزارش قبلی باید همچنان در تاریخچه باشد.
- \`http://127.0.0.1:8765/health\` باید پاسخ \`ok: true\` بدهد.
- \`http://127.0.0.1:8765/api/reports/daily\` باید فهرست گزارش‌ها را برگرداند.
- \`http://127.0.0.1:8765/api/ai/status\` باید وضعیت تنظیم provider را بدون نمایش کلید محرمانه نشان دهد.
- در PowerShell اجرا کنید:

\`\`\`powershell
Get-NetTCPConnection -LocalPort 8765 -State Listen |
  Select-Object LocalAddress, LocalPort
\`\`\`

انتظار: آدرس شنود loopback مانند \`127.0.0.1\` یا \`::1\`؛ نه \`0.0.0.0\` و نه آدرس LAN.

## ۶. معیار قبولی

- [ ] نصب editable بدون خطا
- [ ] Ruff موفق
- [ ] Pytest موفق
- [ ] صفحه فارسی RTL باز می‌شود
- [ ] تولید گزارش قطعی موفق است
- [ ] فایل Markdown ذخیره می‌شود
- [ ] تاریخچه گزارش را نشان می‌دهد
- [ ] گزارش پس از restart باقی می‌ماند
- [ ] سرویس فقط روی loopback گوش می‌دهد
- [ ] کلید provider در UI یا پاسخ API افشا نمی‌شود

## محدودیت پذیرش

این آزمون، صحت داده‌های کارگاه، احجام، ایمنی، انطباق نقشه یا مقررات را تأیید نمی‌کند. AI اختیاری است؛ در صورت فعال‌سازی، متن گزارش به provider انتخاب‌شده ارسال می‌شود و خروجی آن باید از نظر عدد، نام و واقعیت توسط مهندس کنترل شود. SQLite در حالت سکون توسط برنامه رمزنگاری نمی‌شود. آزمون دستی موفق به‌معنای آمادگی SaaS یا انتشار عمومی نیست.
