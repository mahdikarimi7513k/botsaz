# M0 — گزارش یافته‌ها از سورس Faoxima

- ریپو: https://github.com/Mmd-Amir/Faoxima
- نسخه pin: **tag `v1.3.6` = commit `57d3a74eb61192f68f0279355149e96fc93c0a54`**
  (2026-11-27، "Fix some hosts being sensitive to the config.php file"؛ همان
  کامیت HEAD فعلی `main` است. فایل `version` داخل ریپو هنوز `1.3.5` می‌گوید —
  آپ‌استریم bump را فراموش کرده؛ pin روی commit است نه روی فایل version.)
- لایسنس: GPL-3.0 (`LICENSE` بررسی شد). ما سرویس هاست‌شده می‌فروشیم؛ هر patch
  روی کد آپ‌استریم جداگانه در `patches/` نگه داشته می‌شود و سورس دسترس‌پذیر می‌ماند.
- کلون محلی بررسی: `research/faoxima` (gitignore شده؛ در ریپو کامیت نمی‌شود).

## ۱) چه چیزی به‌ازای هر مشتری باید تزریق شود؟

مسیر Docker رسمی آپ‌استریم همین حالا env-based است
(`docker-compose.yml` + `docker/php-entrypoint-configure.php`):

| متغیر محیطی کانتینر مشتری | مقصد در `config.php` | منبع |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | `$APIKEY` | entrypoint-configure.php:42 |
| `TELEGRAM_ADMIN_ID` | `$adminnumber` | :43 |
| `DOMAIN` + `URL_PATH` | `$domainhosts` = `{DOMAIN}/{URL_PATH}` | :44 |
| `DB_HOST` (پیش‌فرض `db`) | `$dbhost` | :41 |
| `DB_NAME` / `DB_USER` / `DB_PASS` | `$dbname` / `$usernamedb` / `$passworddb` | :38-40 |
| (خودکار با `getMe`) | `$usernamebot` | :45 |

- `config.php` در ریپو خالی ship می‌شود؛ entrypoint فقط وقتی `$dbname` خالی
  باشد template می‌کند (entrypoint.sh:18-22) — یعنی روی recreate کانتینر هم
  idempotent است.
- Redis: در نصب پیش‌فرض **استفاده نمی‌شود**. `$redis_host=''` می‌ماند و
  `setting.redis_enabled='0'` است (قابل فعال‌سازی از پنل؛ در آن صورت
  `RedisCache.php:221` خودش `$redis_host` را در config می‌نویسد). سرویس redis
  در compose آپ‌استریم به app وصل نشده (envای دریافت نمی‌کند). تصمیم ما:
  **برای هر مشتری sidecar ردیس نمی‌گذاریم**؛ پیش‌فرض خاموش.
- Secret وب‌هوک (اختیاری): envای `TELEGRAM_WEBHOOK_SECRET` اگر ست باشد
  جای فرمول را می‌گیرد (`lib/WebhookAuth.php:8-12`) ولی نیازمند عبور env به
  php-fpm است؛ ما از فرمول استفاده می‌کنیم (بند ۲).

## ۲) Webhook تلگرام — مسیر دقیق و secret

- URL: `https://{domainhosts}/index.php`
  (installer/index.php:382؛ install.sh:2040 با `URL_PATH=faoxima` پیش‌فرض).
  برای ما: `https://u-xxxxxxxx.{base-domain}/faoxima/index.php`.
- `secret_token` = `sha256("{botToken}_faoxima_webhook_secret")` به‌صورت hex
  (`lib/WebhookAuth.php:14`، installer helpers.php:123، install.sh:2039).
  در پلتفرم با پایتون محاسبه می‌شود:
  `hashlib.sha256(f"{token}_faoxima_webhook_secret".encode()).hexdigest()`.
- `index.php` قبل از هر چیز `FaoximaWebhookAuth::enforce($APIKEY)` را صدا
  می‌زند (index.php:31)؛ هدر `X-Telegram-Bot-Api-Secret-Token` را با
  `hash_equals` چک می‌کند و در صورت خطا 403 می‌دهد.
- `drop_pending_updates=false` در installer ست شده (index.php:392).
- **`webhooks.php` ربطی به تلگرام ندارد**: وب‌هوک پنل‌های Marzban و… است،
  احراز با هدر `X-Webhook-Secret: base64($admin.password)` که در دیتابیس
  مشتری seed می‌شود. مشتری خودش در پنل Faoxima تنظیمش می‌کند؛ پلتفرم دست نمی‌زند.

## ۳) کرون‌ها — چه فایلی، چه فاصله‌ای، داخل کانتینر چطور؟

- یک ورودی واحد، **هر یک دقیقه**:
  `*/1 * * * * curl -s https://{domainhosts}/cron/cron.php`
  (مستندات رسمی install.html بخش «تنظیم کرون‌جاب»؛ و خود کد
  `src/Core/Cron/Crontab.php:377` همین خط را برای یوزر www-data ثبت می‌کند).
- `cron/cron.php` → `src/Cron/Dispatcher.php::run()`: با `flock` روی
  `cron/cron.lock` قفل می‌گیرد، بعد Planner از روی state دیتابیس
  (`setting`، مثلاً `lottery_hour`/`statusday_hour`) jobهای due را حساب و به
  `cronbot/*.php` (۳۶ فایل legacy؛ برای هرکدام معادل `src/Cron/Jobs/*Job.php`)
  تحویل می‌دهد. زمان‌بندی هر job داخل خود Dispatcher است، نه در crontab.
- تحویل jobها دو حالت دارد: CLI (spawn پروسس PHP) یا HTTP به
  `https://{domainhosts}/cronbot/<script>` (Dispatch/Host.php:78،
  Delivery.php). حالت HTTP نیازمند resolve شدن دامنه عمومی از داخل کانتینر
  (hairpin) است.
- نکتۀ مهم: entrypoint آپ‌استریم دیمون `cron` را روشن می‌کند ولی **هیچ
  crontabای ship نمی‌کند** و install.sh داکری هم خطی اضافه نمی‌کند؛ در نصب
  آپ‌استریم خط کرون نهایتاً وقتی از پنل ادمین Faoxima فعال‌سازی کرون زده
  شود ثبت می‌شود. پس در محصول ما provisioner/entrypoint خودش خط کرون را
  می‌نویسد. **تصمیم پیشنهادی (برای تأیید، M2 تست می‌شود):**
  `* * * * * php /var/www/faoxima/cron/cron.php` به‌عنوان www-data داخل
  کانتینر (حالت CLI؛ بدون curl، بدون hairpin DNS). اگر از پنل مشتری خط curl
  هم اضافه شود، flock جلوی اجرای هم‌پوشان را می‌گیرد — بی‌ضرر.

## ۴) نصب بدون تعامل — آیا ممکن است؟ چه چیزی entrypoint ما باید بکند؟

اینستالر وب تعاملی (`installer/index.php`) دقیقاً این ترتیب را دارد و همه‌اش
قابل اتوماسیون است (فیلم ترتیب از helpers.php و install.sh داکری هم تأیید شد):

1. `getMe(token)` — توکن معتبر و username دارد.
2. `getChat(admin_id)` — ⚠️ **مدیر باید اول ربات خودش را Start کرده باشد**
   (index.php:269-275)، وگرنه نصب fail می‌شود. در فلوی فروش (S2) باید به
   مشتری گفتیم «اول رباتت را استارت کن» و همین چک را در پلتفرم انجام دهیم.
3. اتصال دیتابیس `SELECT 1`.
4. نوشتن `config.php` (در Docker:entrypoint خودکار از env).
5. اجرای `table.php` — ساخت/تغییر همه جدول‌ها (idempotent، در installer دو
   پاس با verify). از CLI هم اجرا می‌شود (`dc exec php table.php` در
   install.sh:1368) و خودش fallback envای `DB_*` دارد (table.php:25-48).
   **همین قدم جدول `admin` را هم seed می‌کند**: وقتی جدول admin ساخته شود،
   ردیف مدیر با `id_admin=$adminnumber`، `rule='administrator'`،
   `username='admin'` و پسورد تصادفی+hash درج می‌شود (table.php:798-805).
   پس قدم SQL جدا برای ادمین لازم نیست.
6. `setWebhook` + تأیید با `getWebhookInfo` (URL باید دقیقاً یکی باشد).
7. پیام خوش‌آمد به ادمین (`sendMessage`).
8. پوشه `installer/` خودش را حذف می‌کند (`lib/InstallerCleanup.php` که
   `config.php:144-155` صدایش می‌زند وقتی DB ست شده باشد).

گیت‌های اینستالر وب که ربطی به ما ندارند ولی داکر ما باید پاسشان کند:
PHP ≥ 8.2؛ اکستنشن‌های `curl, pdo_mysql, mysqli, mbstring, json, fileinfo,
openssl, gd, zip` (installer/includes/requirements.php:5-15)؛ مسیرهای قابل
نوشتن: `config.php`, `table.php`, ریشه, `logs/`, `storage/`
(requirements.php:17-26)؛ و «نصب در ساب‌دایرکتوری» (عمق > ۰) که با
`URL_PATH=faoxima` خودکار پاس می‌شود.

**نتیجه: نصب کاملاً بدون تعامل ممکن است.** entrypoint محصول ما =
template کانفیگ (از آپ‌استریم) ← `php table.php` (دو پاس) ← [provisioner:]
setWebhook + getWebhookInfo verify + setChatMenuButton + sendMessage خوش‌آمد.

## ۵) وابستگی به اینستالر تعاملی / مسیر ثابت — چطور دور می‌زنیم؟

- کل اینستالر تعاملی کنار گذاشته می‌شود: در ایمیج محصول `installer/` اصلاً
  وجود ندارد و nginx/Traefik هم مسیرش را deny می‌کند (الگوی آپ‌استریم در
  bot.conf.template:22). `config.php` وقتی DB ست باشد خودش installer را
  پاک می‌کرد؛ ما حذفش کرده‌ایم و `lib/InstallerCleanup.php` فقط به‌صورت
  فایل موجود-ولی-بی‌اثر می‌ماند (config.php:144 با `is_file` گارد دارد).
- مسیر ثابت: کل چیزی که فرض «ساب‌دایرکتوری» می‌خواهد همان URL_PATH است.
  ما برای همه مشتری‌ها `URL_PATH=faoxima` ثابت می‌گذاریم و ساب‌دامین
  تصادفی می‌دهیم؛ وب‌هوک و مینی‌اپ از همین ساخته می‌شوند.
- مینی‌اپ: در `/faoxima/app/` سرو می‌شود. هیچ `setChatMenuButton`ای در کد
  نیست (در کل ریپو گشتیم) ⇒ **provisioner** بعد از setWebhook این را با Bot
  API ست می‌کند: `setChatMenuButton(type=web_app, url=https://{sub}/faoxima/app/)`.
- `table.php` از وب هم قابل اجراست (مسیر آپدیت آپ‌استریم در مستندات).
  برای hardening ما در لایه Traefik/nginx مشتری `table.php` و `installer/`
  را از بیرون deny می‌کنیم و مهاجرت فقط با `docker exec` از provisioner
  انجام می‌شود. (این تغییر در لایه پروکسی ماست، نه سورس — بدون patch.)

## ۶) اکستنشن‌ها و دیتابیس — دو مغایرت با README که باید بدانیم

- README اکستنشن‌های `gd, intl, zip, sodium, curl, pdo_mysql, mbstring` را
  می‌خواهد، ولی Dockerfile آپ‌استریم `intl` و `sodium` را نصب نمی‌کند.
  بررسی کد: `sodium_*` فقط در یک فایل استفاده شده
  (`src/Telegram/Support/QrAndKeys.php:250`) و `paragonie/sodium_compat`
  در composer هست (پلی‌فیل، و `vendor/` کامیت‌شده در ریپو است)؛
  `NumberFormatter`/`Intl*` اصلاً در کد نیست و `ext-intl` در composer فقط
  `suggest` است. **پچ ایمیج ما: `intl` و `sodium` را اضافه می‌کنیم** تا
  هم README پاس شود هم ریسک نماند. (PHP پایه: `php:8.2.35-fpm`.)
- دیتابیس: آپ‌استریم با `mysql:8.0` + `mysql_native_password` تست شده.
  در کل سورس (به‌جز vendor) هیچ collation اختصاصی MySQL 8
  (`utf8mb4_0900_*`) نیست ⇒ **MariaDB مشترک (تصمیم قطعی مشخصات §۳) سازگار
  است**. در M2 روی `mariadb:11.4` تست واقعی می‌گیریم؛ اگر جایی گیر کرد،
  نود MariaDB به MySQL 8.0 سوئیچ می‌شود (فقط envای image).

## ۷) ساختار کانتینر مشتری — تصمیم برای M2 (تأیید لازم)

مشکل: Traefik نمی‌تواند مستقیم با php-fpm حرف بزند (FastCGI لازم دارد) و
compose آپ‌استریم برای هر نصب یک nginx جدا دارد. روی میز:

- **پیشنهاد ما: یک کانتینر به‌ازای هر مشتری** با nginx + php-fpm داخل همان
  کانتینر (entrypoint هر دو را بالا می‌آورد؛ پورت 80 کانتینر به Traefik
  وصل است و labelها روی همین کانتینرند). چرخه حیات (stop/start/delete/
  upgrade) یکپارچه می‌ماند — مطابق روح §۸.
- نوشتن‌پذیری: کد Faoxima در درخت خودش می‌نویسد (`logs/`, `storage/`,
  `cron/.cron_internal_auth`+lock، `cronbot/.runtime/`، فایل `error_log`).
  پس `read_only` کامل ممکن نیست؛ راه‌حل M2: volume مجزا به‌ازای هر مشتری
  برای app dir (دیتابیس بیرون کانتینر است، پس recreate امن است) یا
  read_only + bind مخصوص مسیرهای writable. آپلودهای مشتری در `storage/`
  هستند ⇒ هر چه هست باید persistent باشد. در M2 تصمیم نهایی با تست.

## ۸) محیط توسعه (Windows + Docker)

- این ماشین: Windows، Docker `29.10.1` + Compose `v5.8.1` نصب و در دسترس.
- پایتون هاست فقط 3.14 است و **3.12 روی هاست نصب نیست** — مهم نیست، چون
  طبق مشخصات همه‌چیز (از جمله تست‌ها) داخل کانتینر با Python 3.12 اجرا
  می‌شود؛ روی هاست فقط Docker + Git لازم است.
- توکن ربات فروش و آیدی مالک که دادی: توکن با `getMe` تأیید شد
  (`@Netamoz_bot`) و **در هیچ فایلی نوشته نمی‌شود**؛ در M1 فقط داخل `.env`
  (gitignore‌شده) می‌رود. چون توکن در چت فرستاده شده، اگر جایی لاگ/سکرین‌شات
  شده آن را در نظر داشته باش (`/revoke` در BotFather = توکن جدید).

## ۹) Kurigram و دکمه‌های رنگی (چک زودهنگام برای M5)

آخرین نسخه روی PyPI: `kurigram==2.2.28`. بررسی مستقیم wheel:

- `InlineKeyboardButton(text, icon_custom_emoji_id=..., style=enums.ButtonStyle...)`
  وجود دارد؛ `ButtonStyle` شامل `SUCCESS` (سبز)، `PRIMARY` (آبی)،
  `DANGER` (قرمز)، `DEFAULT` است ⇒ رنگ‌ها **بومی در Kurigram** قابل انجامند
  و fallback با JSON خام لازم نیست (باز هم در M5 با تست واقعی روی
  `@Netamoz_bot` تأیید می‌شود).
- انتیتی `MessageEntityType.CUSTOM_EMOJI` با `custom_emoji_id` هست ⇒ ایموجی
  پرمیوم هم بومی. (شرایط ارسال توسط سشن بات در M5 تست می‌شود؛ fallback طبق
  مشخصات §۶.)

## ۱۰) جمع‌بندی معماری — مغایرت با واقعیت سورس؟

هیچ مغایرت بلاک‌کننده‌ای با مشخصات §۳/§۴ پیدا نشد. سه تنظیم دقیق نسبت به
طرح کلی:

1. «یک کانتینر مستقل» مشتری = nginx+fpm در یک کانتینر (بند ۷).
2. کرون داخل کانتینر با خط CLI خودمان (بند ۳) — آپ‌استریم در Docker خطی
   ثبت نمی‌کند و به self-register پنل تکیه دارد.
3. `URL_PATH=faoxima` ثابت برای همه؛ وب‌هوک
   `https://u-xxxxxxxx.{domain}/faoxima/index.php`؛ مینی‌اپ
   `https://u-xxxxxxxx.{domain}/faoxima/app/` (با setChatMenuButton از طرف
   provisioner).

## فرض‌ها و ریسک‌های باقی‌مانده

- MariaDB 11.4 با table.php (۲۸۹KB مهاجرت SQL) در M2 با اجرای واقعی تست
  می‌شود؛ fallback آن MySQL 8.0 روی همان نود است.
- حالت CLI کرونِ Dispatcher و spawn پروسس‌های cronbot در کانتینر محدودشده
  (cap_drop و…) در M2 تست می‌شود.
- ارسال custom emoji از سشن بات Kurigram در M5 تست می‌شود (fallback آماده).
- pin روی commit است چون `version` فایل آپ‌استریم با تگ هم‌خوان نیست.
