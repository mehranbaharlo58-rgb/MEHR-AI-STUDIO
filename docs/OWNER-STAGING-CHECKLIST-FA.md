# چک‌لیست مالک برای راه‌اندازی Staging — MEHR AI STUDIO

این راهنما فقط برای محیط آزمایشی جداشده است. هیچ‌یک از مراحل زیر به معنی اجازهٔ اتصال به کاربران واقعی، فعال‌سازی تولید پولی، یا انتشار Production نیست.

## 0) مرزهای توقف

- فقط دیتابیس `mehr-ai-studio-staging-isolated` با شناسهٔ `7ce6bc19-ee43-4fb6-980c-c87b9dcb3342` مجاز است.
- دیتابیس `mehr-ai-studio-customers-dev` و هر دیتابیس Production را انتخاب نکن.
- اگر Cloudflare برای فعال‌سازی R2 پرداخت، ارتقای طرح یا تعهد مالی خواست، متوقف شو و قبل از تأیید با من بررسی کن.
- هیچ Secret، Token، API Key یا خروجی حساس را در چت، GitHub Issue، کد یا Screenshot عمومی نفرست.
- هیچ Merge یا Production Deploy انجام نده.
- فعلاً Paid Generation خاموش بماند.

## 1) آماده‌سازی دسترسی Cloudflare

1. وارد حساب Cloudflare مالک پروژه شو.
2. از منوی Workers & Pages، بخش D1 را باز کن.
3. دیتابیس `mehr-ai-studio-staging-isolated` را پیدا کن.
4. شناسه را با مقدار بالا تطبیق بده. اگر نام یا UUID متفاوت بود، ادامه نده.
5. موجودی واقعی دیتابیس را فقط از روی شمارندهٔ Dashboard/API قضاوت نکن. بررسی SQL فقط‌خواندنی در 2026-12-03 این وضعیت را نشان داد: جدول‌های برنامه `tenants` و `customer_credentials` وجود دارند و هر دو فعلاً صفر رکورد دارند؛ جدول داخلی `_cf_KV` نیز وجود دارد. فیلد `label` در جدول فعلی `tenants` اجباری است و ستون‌های سهمیه مقدار پیش‌فرض دارند. مقدار `num_tables: 0` در API با SQL واقعی ناسازگار و قدیمی است.

## 2) اعمال Migrationهای D1

این مرحله دیتابیس Staging را تغییر می‌دهد؛ قبل از اجرای آن، نام و UUID را دوباره بررسی کن.

در محیطی که Node.js و Wrangler نصب است، از ریشهٔ مخزن اجرا کن:

```bash
npx --yes wrangler@4.170.0 d1 migrations apply mehr-ai-studio-staging-isolated --remote --config wrangler.d1-staging.jsonc --env staging
```

سپس وضعیت Migrationها را بررسی کن:

```bash
npx --yes wrangler@4.170.0 d1 migrations list mehr-ai-studio-staging-isolated --remote --config wrangler.d1-staging.jsonc --env staging
```

باید Migrationهای `0001_initial.sql`، `0002_domain_workflows.sql` و `0003_tenant_request_nonces.sql` اعمال‌شده باشند و Migration معوقی باقی نماند. اگر خطا دیدی، فرمان را تکرار نکن؛ خروجی خطا را بدون Secret برای بررسی نگه دار.

## 3) تنظیم Secretهای Worker مخصوص Staging

سه مقدار مستقل و تصادفی با حداقل ۳۲ کاراکتر بساز. هر سه باید متفاوت باشند و فقط در Secret Store محیط Staging قرار بگیرند.

فرمان‌ها را جداگانه اجرا کن؛ هر فرمان مقدار را تعاملی از ورودی امن می‌گیرد:

```bash
npx --yes wrangler@4.170.0 secret put GATEWAY_TOKEN --config wrangler.d1-staging.jsonc --env staging
npx --yes wrangler@4.170.0 secret put TENANT_SIGNING_SECRET --config wrangler.d1-staging.jsonc --env staging
npx --yes wrangler@4.170.0 secret put OWNER_TOKEN --config wrangler.d1-staging.jsonc --env staging
```

این مقادیر را در فایل `.env`، Git، چت یا موبایلِ ناامن ذخیره نکن. اگر Wrangler محیط staging را پیدا نکرد، متوقف شو و خطا را گزارش کن.

## 4) تنظیم سقف‌های هزینه در Staging

در تنظیمات Worker فقط سقف‌های کوچک و غیرصفر برای آزمایش قرار بده. واحد همهٔ مقادیر USD micros است؛ مثلاً 1000000 برابر ۱ دلار است.

متغیرهای موردنیاز:

- `V2_MAX_REQUEST_USD_MICROS`
- `V2_TENANT_DAILY_USD_MICROS`
- `V2_TENANT_MONTHLY_USD_MICROS`
- `V2_GLOBAL_DAILY_USD_MICROS`
- `V2_GLOBAL_MONTHLY_USD_MICROS`

برای این متغیرها مقدار نامحدود یا سقف بالا انتخاب نکن. مقدار دقیق را قبل از شروع تست با هم تعیین می‌کنیم.

## 5) انتشار فقط Worker آزمایشی

بعد از اعمال Migration و ثبت هر سه Secret، فقط Worker اختصاصی Staging را Deploy کن:

```bash
npx --yes wrangler@4.170.0 deploy --config wrangler.d1-staging.jsonc --env staging
```

این فرمان نباید با `wrangler.jsonc` یا Worker اصلی Production جایگزین شود. اگر Wrangler نام Worker دیگری را نشان داد، تأیید نکن.

## 6) آزمون Health

پس از Deploy، مسیر زیر باید با Bearer Token مخصوص Staging پاسخ دهد:

`GET /internal/health`

نتیجهٔ مورد انتظار:

```json
{"ok":true,"service":"mehr-d1-staging-gateway","schema":2,"v2_ready":true}
```

درخواست بدون Token باید `401` بگیرد. Token را در URL یا Screenshot قرار نده.

## 7) فعال‌سازی R2

R2 مستقل از D1 است و در حال حاضر باکت یا Credential متصل به برنامه ایجاد نشده است.

1. از داشبورد Cloudflare بخش R2 Object Storage را باز کن.
2. اگر گزینهٔ Enable / Activate نمایش داده شد، آن را بررسی کن.
3. اگر پرداخت، کارت، ارتقای طرح یا تعهد مالی درخواست شد، همان‌جا متوقف شو.
4. اگر فعال‌سازی بدون تعهد مالی ممکن بود، باکت آزمایشی جداگانه با نام `mehr-ai-studio-staging-assets` بساز.
5. برای آن فقط Token محدود به همان باکت و عملیات لازم بساز؛ دسترسی Account-wide نده.
6. وقتی Runtime سروری Image Studio برای Staging آماده شد، این متغیرها را فقط در Secret Store همان سرویس قرار بده:
   - `MEHR_IMAGE_STORAGE_BACKEND=r2`
   - `CLOUDFLARE_ACCOUNT_ID`
   - `R2_ACCESS_KEY_ID`
   - `R2_SECRET_ACCESS_KEY`
   - `R2_BUCKET_NAME`
   - وابستگی اختیاری R2 در محیط Python: `pip install '.[r2]'`
7. این متغیرها را به Worker مربوط به D1 اضافه نکن؛ R2 adapter فعلی Image Studio از S3-compatible API در Runtime خود برنامه استفاده می‌کند.
8. `MEHR_IMAGE_PAID_GENERATION_ENABLED` باید `false` بماند. فعال‌سازی Storage به‌تنهایی مجوز اجرای درخواست Provider یا خرج‌کردن اعتبار نیست.

تا وقتی تست واقعی Put/Get/Delete موفق نشده، R2 را Storage آماده فرض نکن.

## 8) چیزهایی که فعلاً نباید انجام شوند

- هیچ Tenant واقعی بدون تأیید مالک Provision نشود.
- هیچ اعتبار Image به حسابی Grant نشود، مگر مقدار و شناسهٔ رویداد را مالک صریحاً تأیید کند.
- هیچ Job پولی، Provider call، OAuth واقعی یا ترافیک مشتری اجرا نشود.
- D1 هنوز به‌عنوان منبع اصلی دادهٔ Image Studio یا Hoosha فعال نشود.
- هیچ SQLite/D1 Dual-write انجام نشود.
- هیچ PR ادغام نشود.

## 9) بستهٔ شواهدی که بعد از انجام مراحل لازم است

بدون افشای Secretها، این موارد را نگه دار:

1. نام و UUID دیتابیس انتخاب‌شده.
2. خروجی Migration list با وضعیت اعمال‌شدهٔ هر دو Migration.
3. پاسخ Health با `schema:2` و `v2_ready:true`.
4. نتیجهٔ درخواست Health بدون Token که باید 401 باشد.
5. وضعیت فعال‌سازی R2 و نتیجهٔ تست Put/Get/Delete، اگر فعال‌سازی ممکن شد.
6. هر خطا با حذف Tokenها، URLهای حساس و اطلاعات حساب.

بعد از دریافت این شواهد، آزمون پذیرش Staging، Tenant isolation، rollback، concurrency و recovery را اجرا می‌کنیم. اتصال Image Studio و Hoosha فقط پس از موفقیت این آزمون‌ها و تأیید صریح مالک انجام می‌شود.
