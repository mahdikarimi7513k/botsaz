# راه‌اندازی روی سرور — آموزش قدم‌به‌قدم دقیق

این آموزش فرض می‌کند سرورت **Ubuntu 22.04 یا 24.04** است و با کاربر `root`
یا کاربر دارای `sudo` به آن SSH داری. دامنه‌ات روی Cloudflare است و رکوردهای
DNS را ساخته‌ای (بخش ۰).

> در این متن `<SERVER_IP>` یعنی IP سرور تو و `<YOUR_DOMAIN>` یعنی دامنه‌ات
> روی کلودفلر (مثلاً `example.com`). هیچ توکن/پسورد واقعی در این فایل نیست و
> نباید هم باشد؛ همه سکرت‌ها فقط موقع نصب روی سرور وارد می‌شوند.

---

## ۰) چک‌لیست کلودفلر (قبل از شروع روی سرور)

در `dash.cloudflare.com` ← دامنه‌ات ← **DNS → Records** باید این ۳ رکورد باشند
و هر سه **Proxy خاموش (ابر خاکستری)** باشند:

| Type | Name | IPv4 address | Proxy status |
|---|---|---|---|
| A | `@` | `<SERVER_IP>` | خاموش (خاکستری) |
| A | `*` | `<SERVER_IP>` | خاموش (خاکستری) |
| A | `panel` | `<SERVER_IP>` | خاموش (خاکستری) |

و یک **API Token** برای صدور خودکار SSL داری:
عکس پروفایل ← **My Profile ← API Tokens ← Create Token** ← قالب
**Edit zone DNS** ← Zone Resources روی دامنه‌ی خودت ← **Create Token**.
توکن را همانجا کپی کن؛ روی سرور در قدم نصب ازت می‌پرسد.

⚠️ اگر رکوردی ابر **نارنجی** دارد، صدور SSL وایلدکارد خراب می‌شود؛ خاکستری‌اش کن.

---

## ۱) وصل شدن به سرور با SSH

از ویندوز، PowerShell را باز کن و بزن (با IP و کاربر سرور خودت):

```powershell
ssh root@<SERVER_IP>
```

اگر یوزر سرورت `ubuntu` است:

```powershell
ssh ubuntu@<SERVER_IP>
sudo -i
```

پسورد/کلید SSH را بزن تا وارد شوی. از اینجا به بعد همه دستورها **داخل سرور**
هستند (پرامپت ترمینال سرور را می‌بینی).

## ۲) آماده‌سازی اولیه سرور

```bash
sudo apt update
sudo apt install -y git
```

(اگر `git` از قبل هست، دستور دوم خطا نمی‌دهد و رد می‌شود.)

## ۳) کلون کردن پروژه از گیت‌هاب

```bash
git clone https://github.com/mahdikarimi7513k/botsaz.git
cd botsaz
ls
```

باید این فایل‌ها را ببینی: `README.md`، `docker-compose.yml`، `install.sh`،
`.env.example`، پوشه‌های `products` و `traefik` و `docker`. اگر `ls` همین‌ها را
نشان داد، کلون درست انجام شده.

## ۴) اجرای اینستالر

```bash
sudo bash install.sh
```

اینستالر این کارها را به‌ترتیب انجام می‌دهد: نصب Docker، باز کردن فایروال
فقط روی پورت‌های 22/80/443، ساخت فایل `.env`، و بالا آوردن ۵ سرویس
(Traefik، Postgres، Redis، MariaDB، docker-socket-proxy).

در سؤال‌هایی که می‌پرسد دقیقاً این‌ها را وارد کن:

| سؤال اینستالر | چه بنویسی |
|---|---|
| `BASE_DOMAIN` | دامنه‌ات، مثلاً `<YOUR_DOMAIN>` |
| `PANEL_DOMAIN` | Enter (پیش‌فرض خودکار `panel.<دامنه‌ات>` می‌شود) |
| `ACME_EMAIL` | ایمیلت که به آن اعلان SSL برسد |
| `DNS_PROVIDER` | Enter (پیش‌فرض `cloudflare`) |
| `CLOUDFIRE_API_TOKEN` | توکن قدم ۰ — **فقط روی سرور** paste کن، در چت/گیت‌هاب نفرست |
| پسوردها (`POSTGRES_PASSWORD`، `REDIS_PASSWORD`، `MARIADB_ROOT_PASSWORD`، `MARIADB_PROVISIONER_PASSWORD`) | هر کدام Enter خالی بزن؛ اینستالر پسورد تصادفی قوی می‌سازد و در `.env` می‌گذارد |
| `TELEGRAM_BOT_TOKEN` | توکن ربات فروش `@Netamoz_bot` |
| `TELEGRAM_OWNER_IDS` | `9223498710` |
| `PROVISIONER_API_KEY` | Enter خالی (تصادفی ساخته می‌شود) |

نکته: موقع تایپ پسورد/توکن در ترمینال، کاراکترها نشان داده نمی‌شوند؛ طبیعی است.

اگر وسط کار اینتراپت شد یا خطا داد، دوباره همان دستور را بزن:
`sudo bash install.sh` — اگر `.env` قبلاً ساخته شده باشد دستش نمی‌زند و فقط
استک را بالا می‌آورد.

## ۵) بررسی اینکه همه‌چیز بالا آمده

```bash
docker compose ps
```

باید هر ۵ سرویس را با وضعیت `Up ... (healthy)` ببینی:
`traefik`، `postgres`، `redis`، `mariadb`، `docker-socket-proxy`.

بعد این دو تست را بزن:

```bash
curl -kI https://panel.<YOUR_DOMAIN>
docker compose logs traefik | grep -i acme
```

- `curl`: باید وصل شود (فعلاً پاسخ `404` طبیعی است؛ صفحه پنل در فاز M10
  می‌آید — مهم این است که `Connection refused` یا timeout نباشد).
- لاگ ACME: نباید خطای DNS/توکن بدهد. سرتیفیکیت وایلدکارد `*.<YOUR_DOMAIN>`
  اولین بار وقتی صادر می‌شود که اولین روتر مشتری ساخته شود (فاز M3)؛ کار
  دستی لازم نیست.

## ۶) کارهای روزانه بعد از نصب

```bash
docker compose ps                 # وضعیت سرویس‌ها
docker compose logs -f traefik    # لاگ زنده (Ctrl+C برای خروج)
docker compose restart traefik    # ری‌استارت یک سرویس
docker compose down               # خاموش کردن (دیتا در volumeها می‌ماند)
docker compose up -d              # بالا آوردن دوباره
git pull && docker compose up -d  # آپدیت کد از گیت‌هاب
```

## ۷) قدم بعدی (بعد از اینکه زیرساخت healthy شد)

این نصب فقط **زیرساخت** را بالا آورد. قدم بعدی، تست واقعی یک اینستنس فاکسیماست
(فاز M2 — نقطه توقف): ساخت دیتابیس اینستنس ← اجرای کانتینر محصول با توکن یک
ربات تستی جدا ← ست‌کردن وب‌هوک. دستورات آماده و دقیقش در
[`README.md`](../README.md) بند ۴ هست.

---

## صدور خودکار سرتیفیکیت با Origin CA کلودفلر (پیش‌فرض پروژه — بدون VESSL/ACME)

پروژه خودش سرتیفیکیت وایلدکارد ۱۵ساله را از API کلودفلر می‌گیرد و در
`certs/` می‌گذارد؛ Traefik از همان فایل‌ها سرو می‌کند. به Let's Encrypt
از سرور نیازی نیست.

پیش‌شرط‌ها (یک بار):
- توکن کلودفلر با دسترسی‌های **Zone → DNS → Edit**، **Zone → Zone → Read** و
  **Zone → SSL and Certificates → Edit** روی زون دامنه‌ات.
- رکوردهای `panel` و `*` (و `@` اگر استفاده می‌کنی) **Proxy روشن (نارنجی)** باشند.
- در داشبورد: **SSL/TLS ← Overview ← Full (strict)**.

```bash
cd ~/botsaz && git pull
# توکن و حالت دامنه در .env سرور:
grep -q '^CLOUDFIRE_API_TOKEN=' .env || echo 'CLOUDFIRE_API_TOKEN=<TOKEN>' >> .env
grep -q '^INSTANCE_MODE=' .env && sed -i "s|^INSTANCE_MODE=.*|INSTANCE_MODE=webhook|" .env || echo 'INSTANCE_MODE=webhook' >> .env
docker compose --profile certs up -d cert-issuer   # صدور فایل‌های certs/fullchain.pem + privkey.pem
ls -la certs/
docker compose up -d traefik api sales-bot provisioner worker
curl -I https://panel.<YOUR_DOMAIN>   # از بیرون سرور تست کن (موبایل بدون VPN)
```

سرویس `cert-issuer` روزانه اعتبار را چک می‌کند و اگر کمتر از ۳۰ روز ماند
گواهی جدید می‌گیرد؛ Traefik تغییر فایل را خودش می‌بیند.

---

## روش جایگزین: صدور با VESSL (acme.sh روی هاست)

Traefik ما ACME داخلی ندارد؛ سرتیفیکیت را بیرون از استک می‌گیری و فایل‌هایش
را می‌گذاری در `~/botsaz/certs/`:

```bash
# ۱) نصب VESSL روی سرور
bash -c "$(curl -fsSL https://raw.githubusercontent.com/azavaxhuman/VESSL/main/vessl.sh)"

# ۲) داخل منوی VESSL:
#    [8] Settings        ← ایمیل + توکن Cloudflare (Edit zone DNS) را ذخیره کن
#    [3] Check domain    ← دامنه‌ات را بده (preflight + تست staging)؛ باید پاس شود
#    [2] Issue wildcard  ← دامنه را بده (hdi-code.ir و *.hdi-code.ir)
#       مسیر خروجی را ~/botsaz/certs/ بده (اگر پیش‌فرض /certs داد، فایل‌ها را کپی کن):
#       cp /certs/fullchain.pem /certs/privkey.pem ~/botsaz/certs/

# ۳) ری‌استارت Traefik تا سرتیفیکیت فایلی را بردارد
cd ~/botsaz && mkdir -p certs
# (فایل‌های fullchain.pem و privkey.pem باید در certs/ باشند)
docker compose restart traefik
docker compose logs traefik | grep -i acme   # دیگر نباید خطای ACME ببینی
```

تمدید خودکار با کرون acme.sh انجام می‌شود (VESSL آن را نصب می‌کند) و فایل‌ها
دوباره در همان مسیر نوشته می‌شوند؛ Traefik با `providers.file.watch` تغییر
فایل را می‌بیند.

> تست قبل از VESSL: `curl -sI https://acme-v02.api.letsencrypt.org/directory | head -1`
> اگر از خودِ سرور خطای اتصال داد، LE از این سرور در دسترس نیست و VESSL هم
> نمی‌تواند صادر کند — در آن صورت تنها راه بدون ACME، سرتیفیکیت Origin CA
> کلودفلر است (از داشبورد: SSL/TLS ← Origin Server) با رکوردهای پروکسی‌شده.

---

## حالت تانل کلودفلر (بدون صدور سرتیفیکیت روی سرور)

اگر سرور به Let's Encrypt/ZeroSSL وصل نمی‌شود یا نمی‌خواهی ACME روی سرور باشد:
در داشبورد کلودفلر ← **Zero Trust ← Networks ← Tunnels ← Create a tunnel**
یک تانل بساز (مثلاً `botsaz`) و توکن کانکتورش را بردار. برای تانل این دو
**Public Hostname** را هم اضافه کن (ساخت CNAME پروکسی‌شده خودکار انجام می‌شود؛
اگر رکورد A برای `panel` و `*` داری اول حذفشان کن تا تداخل نکنند):

| Subdomain | Domain | Service URL |
|---|---|---|
| `panel` | `<YOUR_DOMAIN>` | `http://traefik:80` |
| `*` | `<YOUR_DOMAIN>` | `http://traefik:80` |

بعد روی سرور:

```bash
cd ~/botsaz && git pull
# INSTANCE_MODE و توکن تانل را در .env ست کن (اگر خط نبود اضافه می‌شود):
grep -q '^INSTANCE_MODE=' .env && sed -i "s|^INSTANCE_MODE=.*|INSTANCE_MODE=tunnel|" .env || echo 'INSTANCE_MODE=tunnel' >> .env
grep -q '^CLOUDFLARE_TUNNEL_TOKEN=' .env && sed -i "s|^CLOUDFLARE_TUNNEL_TOKEN=.*|CLOUDFLARE_TUNNEL_TOKEN=<TOKEN>|" .env || echo 'CLOUDFLARE_TUNNEL_TOKEN=<TOKEN>' >> .env
docker compose -f docker-compose.yml -f docker-compose.tunnel.yml --profile tunnel up -d
```

در این حالت TLS عمومی را لبه‌ی کلودفلر می‌بندد؛ Traefik فقط HTTP داخلی
می‌گیرد (بدون ریدایرکت) و اینستنس‌های مشتری با وب‌هوک + مینی‌اپ روی
`https://u-xxxxxxxx.<YOUR_DOMAIN>/faoxima/...` از همان تانل سرو می‌شوند.

---

## عیب‌یابی سریع

| مشکل | راه‌حل |
|---|---|
| `git: command not found` | قدم ۲ را کامل بزن (`sudo apt install -y git`) |
| `Permission denied` روی دستورها | دستور را با `sudo` بزن یا اول `sudo -i` کن |
| `docker compose: command not found` | اینستالر را دوباره اجرا کن (`sudo bash install.sh`)؛ پلاگین Compose را نصب می‌کند |
| یک سرویس `unhealthy` می‌ماند | `docker compose logs <اسم‌سرویس>` را ببین؛ معمولاً چند ثانیه اول طبیعی است، اگر ماند بسته به سرویس لاگش را بررسی کن |
| `curl` به دامنه وصل نمی‌شود | رکوردهای DNS قدم ۰ را چک کن (IP درست؟ ابر خاکستری؟)؛ انتشار DNS چند دقیقه طول می‌کشد: `ping panel.<YOUR_DOMAIN>` |
| سرتیفیکیت صادر نمی‌شود (لاگ ACME خطا می‌دهد) | توکن کلودفلر معتبر و محدود به Zone همان دامنه باشد؛ رکوردها خاکستری باشند |
| پورت 80/443 اشغال است | `sudo ss -tlnp \| grep -E ':80\|:443'` پروسس اشغال‌کننده را نشان می‌دهد؛ معمولاً آپاچی/انجین‌ایکس قبلی است و باید متوقف شود |
