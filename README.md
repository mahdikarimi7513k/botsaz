# پلتفرم فروش هاست ربات تلگرام (Bot-Hosting SaaS)

پلتفرم کامل و production-ready که در آن کاربران از طریق یک ربات تلگرام فروش
(و Mini App) نمونه‌ی آماده‌ی ربات اوپن‌سورس **Faoxima** را اجاره می‌کنند؛
فقط توکن ربات خودشان و آیدی عددی ادمین را می‌دهند و ربات‌شان روی سرورهای ما
با یک ساب‌دامین تصادفی (`u-xxxxxxxx.<دامنه>`) و SSL خودکار فعال می‌شود.

- سورس محصول (pin شده): https://github.com/Mmd-Amir/Faoxima —
  تگ `v1.3.6` = کامیت `57d3a74eb61192f68f0279355149e96fc93c0a54`
- یافته‌های بررسی سورس: [`docs/M0-faoxima-report.md`](docs/M0-faoxima-report.md)
- اسکیل‌های نصب‌شده برای این پروژه: [`.opencode/skills-manifest.md`](.opencode/skills-manifest.md)

## وضعیت مایلستون‌ها

| مایلستون | محتوا | وضعیت |
|---|---|---|
| M0 | بررسی سورس Faoxima (env، webhook، cron، نصب بدون تعامل) | ✅ انجام و تأیید شد |
| M1 | زیرساخت: Traefik/Postgres/Redis/MariaDB/socket-proxy، `install.sh`، `.env.example` | ✅ انجام و روی ویندوز تست شد |
| M2 | ایمیج محصول Faoxima + entrypoint + تست یک اینستنس | ✅ ایمیج و اینستنس لوکال تست شد؛ تست با ربات واقعی = نقطه توقف پیش رو |
| M3 به بعد | Provisioner، دیتابیس/کیف‌پول، ربات فروش، پرداخت، صورتحساب، پنل ادمین، Mini App | برنامه‌ریزی شده |

> سورس Faoxima در M2 به‌صورت pin‌شده و دست‌نخورده وارد پروژه شد:
> [`products/faoxima/src/`](products/faoxima/SOURCE.md) — هیچ فایلی از
> آپ‌استریم ویرایش نشده؛ همه رفتار پلتفرم ما بیرون از `src/` است
> (entrypoint، nginx، کانفیگ php/supervisor در `products/faoxima/platform/`).
> تغییر روی خود کد آپ‌استریم لازم شود، به‌صورت پچ جدا در `patches/` می‌آید.

---

## ۱) اجرای لوکال روی ویندوز (تست زیرساخت — M1)

**پیش‌نیاز:** Docker Desktop نصب و روشن باشد + Git.

```powershell
# ۱) ساخت فایل محیطی از روی الگو
Copy-Item .env.example .env

# ۲) در فایل .env این مقادیر را عوض کن:
#    TRAEFIK_HTTP_PORT=18080
#    TRAEFIK_HTTPS_PORT=18443
#    BASE_DOMAIN=example.com          (فعلاً نمونه؛ برای تست لوکال مهم نیست)
#    POSTGRES_PASSWORD= / REDIS_PASSWORD= / MARIADB_ROOT_PASSWORD=
#    MARIADB_PROVISIONER_PASSWORD=    (هر چهارتا را یک رشته تصادفی قوی بگذار)
```

ساخت پسورد تصادفی در PowerShell (هر بار اجرا کن و خروجی را در `.env` بگذار):

```powershell
-join ((48..57)+(97..122) | Get-Random -Count 32 | ForEach-Object {[char]$_})
```

```powershell
# ۳) بالا آوردن استک با overlay تست لوکال
docker compose -f docker-compose.yml -f docker-compose.test.yml up -d

# ۴) تست روتینگ و HTTPS (با --resolve دامنه نمونه به لوکال اشاره می‌کند)
curl.exe -k https://plat.example.com:18443/ --resolve plat.example.com:18443:127.0.0.1
curl.exe -k https://u-test01.example.com:18443/ --resolve u-test01.example.com:18443:127.0.0.1
# انتظار: خروجی whoami هر کانتینر (Hostname متفاوت برای هر هاست)

# ۵) وضعیت و خاموش کردن
docker compose -f docker-compose.yml -f docker-compose.test.yml ps
docker compose -f docker-compose.yml -f docker-compose.test.yml down -v   # -v = حذف دیتای تست
```

نکته: overlay تست (`docker-compose.test.yml`) عمداً ACME را خاموش می‌کند و
Traefik با سرتیفیکیت پیش‌فرض خودش جواب می‌دهد. این فایل **نباید روی سرور
پرود لود شود**؛ فقط برای تست لوکال است که دامنه واقعی نداریم.

---

## ۲) اجرای واقعی روی سرور با دامنه (Production — Ubuntu)

### قدم ۰ — دامنه و DNS
1. یک دامنه بخر (مثلاً از رجیسترار ایرانی/خارجی) و DNS آن را به **Cloudflare**
   منتقل کن (اکانت رایگان کافی است):
   Cloudflare → Add a site → دامنه را وارد کن → پلن Free → در رجیسترار،
   nameserverهای داده‌شده توسط کلودفلر را جایگزین کن → چند دقیقه صبر کن تا
   وضعیت دامنه Active شود.
2. در کلودفلر (DNS → Records) این رکوردها را بساز — **همه با حالت خاکستری
   (DNS only / Proxy خاموش)**، چون Traefik روی سرور خودمان SSL را مستقیم
   ترمینیت می‌کند و پراکسی کلودفلر جلوی صدور وایلدکارد را می‌گیرد:

   | Type | Name | Content |
   |---|---|---|
   | A | `@` | IP سرور |
   | A | `*` | IP سرور |
   | A | `panel` | IP سرور |

   رکورد `*` همان وایلدکاردی است که همه اینستنس‌های مشتری
   (`u-xxxxxxxx.<دامنه>`) از آن استفاده می‌کنند.

### قدم ۱ — توکن DNS برای صدور خودکار SSL (DNS-01)
Traefik برای سرتیفیکیت وایلدکارد باید بتواند یک رکورد TXT در DNS تو بسازد:
1. Cloudflare → My Profile → API Tokens → Create Token →
   قالب آماده‌ی **Edit zone DNS** را انتخاب کن و Zone را محدود کن به همان دامنه.
2. توکن ساخته‌شده را در `.env` سرور بگذار: `CLOUDFIRE_API_TOKEN=...`
   (اگر DNS پروایدر دیگری داری: مقدار `DNS_PROVIDER` در `.env` را عوض کن
   و توکن همان پروایدر را بگذار — Traefik/lego از route53 و hetzner و… هم
   پشتیبانی می‌کند.)

### قدم ۲ — نصب روی Ubuntu 22.04/24.04
```bash
sudo bash install.sh
```
این اسکریپت: Docker + Compose را نصب می‌کند، فایروال ufw را فقط روی
پورت‌های 22/80/443 باز می‌کند، فایل `.env` را تعاملی می‌سازد (پسوردهای
خالی را خودش تصادفی تولید می‌کند)، و استک را بالا می‌آورد.

در `.env` اینها را حتماً درست وارد کن: `BASE_DOMAIN` (دامنه‌ات)،
`PANEL_DOMAIN` (پیش‌فرض `panel.<دامنه>`), `ACME_EMAIL` (ایمیلت)،
`CLOUDFIRE_API_TOKEN`، `TELEGRAM_BOT_TOKEN` (توکن ربات فروش)،
`TELEGRAM_OWNER_IDS` (آیدی عددی خودت).

### قدم ۳ — سرتیفیکیت وایلدکارد با VESSL (فایلی، بدون ACME داخلی)
Traefik ما ACME داخلی ندارد؛ سرتیفیکیت را با VESSL می‌گیری و در `certs/` می‌گذاری:
```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/azavaxhuman/VESSL/main/vessl.sh)"
# داخل منو: [8] Settings ← توکن کلودفلر و ایمیل را ذخیره کن
#           [3] Check domain ← preflight
#           [2] Issue wildcard ← دامنه‌ات؛ مسیر خروجی: ~/botsaz/certs/
docker compose restart traefik
```
جزئیات کامل در [`docs/server-setup.md`](docs/server-setup.md) آمده است.

### قدم ۴ — راه‌اندازی و بررسی
```bash
docker compose up -d
docker compose ps                 # همه سرویس‌ها باید healthy باشند
curl -I https://panel.<دامنه>    # مینی‌اپ پلتفرم با سرتیفیکیت معتبر بالا می‌آید
```

---

## ۳) حالت تانل — وقتی سرور/دامنه نداری (فقط تست و توسعه)

اگر می‌خواهی روی همین ویندوز یک اینستنس واقعی فاکسیما را به تلگرام وصل کنی،
وب‌هوک تلگرام نیاز به یک آدرس HTTPS عمومی دارد. دو راه:

### الف) Cloudflare Tunnel (پایدار — برای تست چندباره مناسب)
پیش‌نیاز: یک دامنه روی کلودفلر (حتی رایگان‌قیمت) + نصب `cloudflared`:

```powershell
winget install --id Cloudflare.cloudflared
cloudflared tunnel login                       # مرورگر باز می‌شود، دامنه‌ات را انتخاب کن
cloudflared tunnel create botsaz-dev           # یک تانل نام‌دار می‌سازد
cloudflared tunnel route dns botsaz-dev panel.example.com
cloudflared tunnel route dns botsaz-dev u-test.example.com
```

فایل `~/.cloudflared/config.yml` (ترافیک را به Traefik لوکال روی 18443 می‌فرستد):

```yaml
tunnel: <شناسه تانل که دستور create داد>
credentials-file: <مسیر فایل credentials همان تانل>
ingress:
  - hostname: panel.example.com
    service: https://localhost:18443
    originRequest:
      noTLSVerify: true        # چون Traefik لوکال سرتیفیکیت واقعی ندارد
  - hostname: "*.example.com"  # همه اینستنس‌ها (بعد از M2/M3)
    service: https://localhost:18443
    originRequest:
      noTLSVerify: true
  - service: http_status:404
```

```powershell
cloudflared tunnel --config $HOME\.cloudflared\config.yml run botsaz-dev
curl.exe -k https://panel.example.com/    # باید به Traefik لوکال برسد
```

### ب) ngrok (سریع‌ترین راه برای تست تک‌اینستنس)
```powershell
winget install ngrok
ngrok http 18443 --host-header=plat.example.com
```
ngrok یک آدرس HTTPS تصادفی می‌دهد. برای تست اولیه کافی است، ولی با هر
ری‌استارت آدرس عوض می‌شود و باید وب‌هوک را دوباره ست کنی.

> ⚠️ **تانل فقط برای تست است.** در پرود، سرور مستقیم با دامنه واقعی
> (بند ۲) استفاده می‌شود: پایدارتر، بدون واسطه، و وایلدکارد واقعی.

---

## ۴) حالت پیش‌فرض فعلی: بدون دامنه و بدون تانل (Polling)

برای اینکه پلتفرم بدون هیچ دامنه/سرتیفیکیت/تانلی کار کند، تحویل آپدیت‌های
تلگرام به اینستنس‌های مشتری با **polling** انجام می‌شود نه webhook:
کانتینر هر آپدیت را با `getUpdates` از تلگرام می‌گیرد و داخل خودش به
فاکسیما تحویل می‌دهد (`products/faoxima/platform/poller.php`، متغیر
`FAOXIMA_POLLING=1`، پیش‌فرض پلتفرم `INSTANCE_MODE=polling` در `.env.example`).
ربات فروش هم ذاتاً polling است (Kurigram). در این حالت اینستنس فقط خروجی
اینترنت (برای `api.telegram.org`) و دیتابیس MariaDB می‌خواهد.

محدودیت‌های صادقانه‌ی این حالت (MVP):
- مینی‌اپ و پنل وب فاکسیما آدرس عمومی ندارند ← مدیریت فقط داخل تلگرام.
- درگاه‌های پرداخت داخل فاکسیما که کال‌بک عمومی می‌خواهند کار نمی‌کنند.
- پرداخت کیف‌پول پلتفرم در این حالت دستی است (کارت‌به‌کارت با رسید و تأیید ادمین داخل ربات).
- برگشت به حالت webhook با دامنه/`ACME` ممکن است (`INSTANCE_MODE=webhook`)، هر وقت خواستی.

تست لوکال حالت polling (بدون دامنه/تونل/Traefik):
```powershell
docker compose -f docker-compose.yml up -d mariadb
# ساخت دیتابیس m2poll + یوزر آن (مثل قدم ساخت دیتابیس پایین، با نام m2poll)
docker compose -f docker-compose.yml -f docker-compose.m2-polling-test.yml up -d --build faoxima-m2poll
docker compose -f docker-compose.yml -f docker-compose.m2-polling-test.yml logs -f faoxima-m2poll
# در این حالت به @BotFather و یک آدرس عمومی نیازی نیست؛ فقط /start به ربات کافی است.
```

## ۵) تست واقعی یک اینستنس فاکسیما (M2 — حالت webhook با دامنه)

پیش‌شرط‌ها:
1. یک ربات تستی جدا از **@BotFather** بساز (غیر از ربات فروش `@Netamoz_bot`).
2. با اکانت ادمین (`TELEGRAM_OWNER_IDS`) آن ربات را **Start** کن —
   بدون این قدم نصب فاکسیما در مرحله `getChat(admin)` خطا می‌دهد
   (نکته از روی سورس: `installer/index.php:269-275`).
3. یک آدرس HTTPS عمومی در دسترس باشد: دامنه واقعی (بند ۲) یا تانل (بند ۳).

وب‌هوک هر اینستنس روی این آدرس ست می‌شود:
`https://u-xxxxxxxx.<دامنه>/faoxima/index.php`
و مینی‌اپ مشتری روی `https://u-xxxxxxxx.<دامنه>/faoxima/app/` خواهد بود.
(جزئیات کامل تزریق env، secret وب‌هوک و کرون در گزارش M0 آمده است.)

دستورات تست دستی واقعی (تا قبل از Provisioner در M3، همین کار را دستی می‌کنیم):
ایمیج محصول از قبل ساخته شده است (`botsaz/faoxima:1.3.6-57d3a74`).
روی زیرساخت بالا آمده (بند ۱ یا ۲) اول دیتابیس و یوزر اینستنس را بساز:

```sql
CREATE DATABASE u_m2test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'u_m2test'@'%' IDENTIFIED BY '<پسورد تصادفی قوی>';
GRANT ALL PRIVILEGES ON u_m2test.* TO 'u_m2test'@'%';
```

بعد اینستنس را با env واقعی بالا بیاور (مقادیر را با تست خودت عوض کن):

```bash
docker run -d --name faoxima-u-m2test \
  --network ${COMPOSE_PROJECT_NAME:-botsaz}_edge --network ${COMPOSE_PROJECT_NAME:-botsaz}_customerdata \
  -e DB_HOST=mariadb -e DB_NAME=u_m2test -e DB_USER=u_m2test -e DB_PASS='<همان پسورد>' \
  -e TELEGRAM_BOT_TOKEN='<توکن ربات تستی>' -e TELEGRAM_ADMIN_ID='<آیدی عددی ادمین>' \
  -e DOMAIN='u-m2test.example.com' \
  botsaz/faoxima:1.3.6-57d3a74
```

`DOMAIN` باید دقیقاً هاستی باشد که از اینترنت با HTTPS در دسترس است
(دامنه واقعی بند ۲ یا هاست تانل بند ۳). وقتی کانتینر healthy شد، وب‌هوک را ست کن
(secret در PowerShell: محاسبه‌ی هش پایین؛ در bash با `sha256sum`):

```powershell
$token = '<توکن ربات تستی>'
$secret = -join ([System.BitConverter]::ToString([System.Security.Cryptography.SHA256]::HashData([System.Text.Encoding]::UTF8.GetBytes("${token}_faoxima_webhook_secret"))) -replace '-','').ToLower()
curl.exe -s -F "url=https://u-m2test.example.com/faoxima/index.php" -F "secret_token=$secret" "https://api.telegram.org/bot$token/setWebhook"
curl.exe -s "https://api.telegram.org/bot$token/getWebhookInfo"   # last_error_message نباید باشد
```

در نهایت با اکانت ادمین ربات تستی را `/start` بزن؛ باید منوی فاکسیما را ببینی.

---

## ۶) دستورات پرکاربرد و عیب‌یابی

```bash
docker compose ps                          # وضعیت سرویس‌ها
docker compose logs -f <service>           # لاگ (traefik/postgres/redis/mariadb)
docker compose down                        # خاموش کردن (دیتا می‌ماند)
docker compose down -v                     # خاموش کردن + حذف دیتای تست
docker compose up -d                       # بالا آوردن دوباره
```

| مشکل | علت محتمل / راه‌حل |
|---|---|
| `docker: command not found` یا خطای daemon | Docker Desktop (ویندوز) یا سرویس docker (سرور) روشن نیست: `systemctl status docker` |
| پورت 80/443 اشغال است | روی ویندوز از پورت‌های 18080/18443 استفاده کن (بند ۱)؛ روی سرور پروسس اشغال‌کننده را با `ss -tlnp` پیدا کن |
| سرتیفیکیت صادر نمی‌شود | رکوردهای DNS باید **خاکستری (DNS only)** باشند؛ توکن `CLOUDFIRE_API_TOKEN` معتبر و محدود به Zone باشد؛ لاگ traefik را ببین |
| وب‌هوک 403 می‌دهد | `secret_token` اشتباه است؛ فرمول: `sha256("<botToken>_faoxima_webhook_secret")` |
| نصب فاکسیما در `getChat` گیر می‌کند | مدیر هنوز ربات جدید را Start نکرده است (بند ۴-۲) |
| دامنه نمونه لوکال جواب نمی‌دهد | `--resolve` را فراموش کرده‌ای یا overlay تست لود نشده است |

---

## معماری در یک نگاه

سه شبکه جدا در compose:
- **`edge`** — Traefik + کانتینر اینستنس‌های مشتری (فقط همین‌ها به اینترنتِ رو به کاربر وصل‌اند)
- **`backend`** — Postgres، Redis، ربات فروش، API، ورکرها، Provisioner (اینستنس مشتری هرگز اینجا نیست)
- **`customerdata`** — MariaDB ↔ اینستنس‌ها (هر مشتری فقط با یوزر دیتابیس خودش)

پورت‌های دیتابیس‌ها روی هاست publish نمی‌شوند. دسترسی به Docker فقط از
طریق `docker-socket-proxy` و فقط برای Provisioner است
(توجه: کنترل سوکت داکر عملاً root روی هاست است — به همین دلیل هیچ سرویس
دیگری آن را mount نمی‌کند).

## رعایت لایسنس GPL

ما «سرویس هاست‌شده» می‌فروشیم، نه خود سورس فاکسیما را. سورس آپ‌استریم:
https://github.com/Mmd-Amir/Faoxima (GPL-3.0) و در دسترس مشتریان می‌ماند.
هر تغییری که روی کد محصول بدهیم به‌صورت پچ جدا در `patches/` نگه داشته
می‌شود (از M2) تا تعهدات GPL (ذکر منبع، دسترس‌پذیری سورس و تغییرات) رعایت شود.

## امنیت

- سکرت‌ها فقط در `.env` (gitignore شده، روی سرور `chmod 600`).
  `.env.example` فقط placeholder دارد و هیچ توکن واقعی در ریپو نیست.
- توکن ربات‌های مشتری و پسورد دیتابیس هر اینستنس رمزنگاری‌شده ذخیره و در
  لاگ‌ها mask می‌شوند.
