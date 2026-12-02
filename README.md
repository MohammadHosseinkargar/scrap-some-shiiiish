# اسکرپر خودروهای کارکرده DubiCars برای Gaarazh.ir


جمع‌آوری داده‌های آگهی خودروهای کارکرده از دوبی‌کارز (DubiCars) و ذخیره آن‌ها در PostgreSQL، به همراه یک API با FastAPI برای استفاده در Gaarazh.ir.

این نسخه بر پایه مجوز کتبی دوبی‌کارز (نامه رسمی برای Gaarazh.ir) بازنویسی شده است:

- فقط اطلاعات عمومی آگهی‌های خودروی کارکرده و تصاویر عمومی خودروها خوانده می‌شود.
- حداکثر **۵ اجرای کامل در هر ۶۰ دقیقه غلتان** مجاز است. این محدودیت تعداد «اجرا» است، نه تعداد درخواست HTTP.
- ابزار مرورگر (Playwright/Chromium) مجاز است.
- سامانه هیچ‌گاه Cloudflare، احراز هویت، CAPTCHA یا سایر کنترل‌های امنیتی را دور نمی‌زند. در صورت مسدودشدن دسترسی، اجرا متوقف می‌شود و علت گزارش می‌شود.

> این برنامه هیچ داده‌ای را حدس نمی‌زند. اگر یک مقدار در صفحه نباشد، همان فیلد خالی (`NULL`) می‌ماند.

---

## اجرا با یک دستور (صفر تا صد)

اگر نمی‌خواهی هیچ مرحله‌ای را دستی انجام بدهی، فقط این را اجرا کن:

```powershell
python start.py
```

`start.py` خودش Docker را تشخیص می‌دهد: اگر Docker نصب و در حال اجرا باشد مسیر Docker را می‌رود (ساخت ایمیج ← بالا آوردن PostgreSQL ← migration ← اجرای اسکرپر) و در غیر این صورت مسیر پایتون محلی را (ساخت `venv` ← نصب کتابخانه‌ها ← نصب Chromium ← بررسی پایگاه داده ← migration ← اجرا). هر مرحله با نوار درصد و زمان سپری‌شده نشان داده می‌شود و در پایان کد خروج اسکرپر گزارش می‌شود:

| کد خروج | معنی |
| --- | --- |
| `0` | اجرا بدون خطا تمام شد (یا سقف ۵ اجرا در ساعت اجازهٔ شروع نداد و چیزی مصرف نشد) |
| `1` | خطا در پایگاه داده یا سایتمپ |
| `2` | دسترسی رد شد (Cloudflare)؛ هیچ تلاشی برای دور زدن انجام نشد |
| `130` | با Ctrl+C متوقف شد؛ پیشرفت ذخیره شده است |

| دستور | کار |
| --- | --- |
| `python start.py` | یک اجرای کامل (معادل `--once`) |
| `python start.py --continuous` | اجراهای پشت سر هم تا توقف |
| `python start.py --no-scrape` | فقط آماده‌سازی، بدون اجرای اسکرپر |
| `python start.py --docker` | اجبار مسیر Docker (اگر Docker نباشد خطا می‌دهد) |
| `python start.py --local` | اجبار مسیر پایتون محلی |
| `python start.py --limit 300` | سقف آگهی همین اجرا (روی `MAX_LISTINGS_PER_RUN` اولویت دارد) |
| `python start.py --headed` | پنجرهٔ Chromium دیده شود (فقط مسیر محلی) |

سقف ۵ اجرا در هر ۶۰ دقیقه و توقف در صورت مسدودشدن دسترسی داخل خود اسکرپر اعمال می‌شود؛ `start.py` آن را دور نمی‌زند و هیچ مرحلهٔ امنیتی را هم دور نمی‌زند.

---

## اجرا با یک دستور روی Ubuntu 22.04 (سرور)

روی سرور اوبونتو فقط همین یک فایل لازم است؛ هیچ چیز دیگری دستی نصب نمی‌شود:

```bash
sudo bash start.sh
```

اگر با sudo اجرا نشود، خودش با sudo دوباره بالا می‌آید (نصب بسته‌ها به root نیاز دارد). مراحلی که انجام می‌دهد:

1. سیستم و فایل‌های پروژه را بررسی می‌کند.
2. اگر Docker نباشد با نصب‌کنندهٔ رسمی `get.docker.com` نصبش می‌کند (اگر نصب باشد ولی daemon خاموش باشد، روشنش می‌کند) و نسخهٔ compose را چک می‌کند: ۲.۲۴ یا بالاتر لازم است.
3. اگر `.env` نباشد از `.env.example` می‌سازد؛ اگر باشد دست نمی‌زند.
4. ایمیج را می‌سازد (پایتون، Chromium و کتابخانه‌های سیستمی داخلش؛ بار اول حدود ۱.۵ گیگابایت دانلود).
5. PostgreSQL را بالا می‌آورد و تا آماده‌شدنش صبر می‌کند (پورت ۵۴۳۲ به بیرون منتشر نمی‌شود، پس با PostgreSQL خود سرور تعارض ندارد).
6. migration را اجرا می‌کند.
7. اسکرپر را با درصد اجرا می‌کند؛ درصد از نسبت آگهی‌های پردازش‌شده به سهمیهٔ همان اجرا می‌آید.

| دستور | کار |
| --- | --- |
| `sudo bash start.sh` | یک اجرای کامل |
| `sudo bash start.sh --continuous` | اجراهای پشت سر هم تا توقف |
| `sudo bash start.sh --no-scrape` | فقط نصب و آماده‌سازی، بدون اجرای اسکرپر |
| `sudo bash start.sh --limit 300` | سقف آگهی همین اجرا (روی `MAX_LISTINGS_PER_RUN` اولویت دارد) |

کد خروج همان جدول بالاست (`0` بدون خطا، `1` خطا، `2` دسترسی رد شد، `130` توقف). لاگ کامل در `./logs/scraper.log` است. اگر خروجی به ترمینال نباشد (cron یا systemd)، جای نوار درصد یک خط ساده در هر ۱۰٪ چاپ می‌شود.

برای اجرای زمان‌بندی‌شده (هر ۲۰ دقیقه)، nginx و پشتیبان‌گیری، بخش «اجرا روی سرور Ubuntu 22.04» را پایین‌تر ببین.

---

## ۱. پیش‌نیازها (ویندوز ۱۰/۱۱)

| نیازمندی | توضیح |
| --- | --- |
| Python | نسخه ۳.۱۱ یا بالاتر (پروژه با ۳.۱۴ آزمایش شده است) |
| PostgreSQL | نسخه ۱۴ یا بالاتر، نصب‌شده روی همان سیستم (بدون Docker) |
| PowerShell | PowerShell 5.1 یا PowerShell 7 |
| اینترنت | برای نصب بسته‌ها، دریافت Chromium و خواندن sitemap |

اگر نمی‌خواهی هیچ‌چیز روی ویندوز نصب کنی، بخش «اجرا با Docker» را بخوان: فقط Docker Desktop لازم است و پایتون، Chromium و PostgreSQL داخل کانتینر می‌آیند. برای نصب مستقیم، از بخش ۲ ادامه بده.

---

## اجرا با Docker (بدون نصب Python و PostgreSQL)

مسیر «سیستم خام»: تنها چیزی که نصب می‌شود **Docker Desktop** است؛ پایتون، Chromium با تمام کتابخانه‌های سیستمی و PostgreSQL داخل کانتینر آماده می‌شوند.

پیش‌نیاز: ویندوز ۱۰/۱۱ ۶۴ بیتی، WSL2 و Docker Desktop 4.27 یا بالاتر (Compose نسخه ۲.۲۴+). برای بررسی:

```powershell
docker --version
docker compose version
```

فایل‌های مربوطه:

| فایل | نقش |
| --- | --- |
| `Dockerfile` | ایمیج بر پایه `mcr.microsoft.com/playwright/python:v1.56.0-jammy` (Chromium از پیش نصب) |
| `docker/entrypoint.sh` | انتظار برای PostgreSQL ← اجرای migration ← اجرای دستور |
| `docker-compose.yml` | سرویس‌های `db`، `api` و `scraper` |
| `.dockerignore` | جلوگیری از ورود `venv`، `.env`، لاگ‌ها و داده‌های محلی به ایمیج |

### گام ۱: فایل تنظیمات

```powershell
cd C:\Users\MohamadHossein\Downloads\dubicars_scraper
copy .env.example .env
```

`DATABASE_URL` را برای داکر تغییر نده؛ compose خودش آن را به `db:5432` تنظیم می‌کند و مقدار داخل `environment` بر `.env` اولویت دارد. بقیهٔ کلیدها (`MAX_LISTINGS_PER_RUN`، `BATCH_SIZE`، `CONCURRENCY`، `REQUEST_DELAY_SECONDS`، `CHALLENGE_SETTLE_SECONDS`) همان‌طور که در `.env` نوشته‌ای به کانتینر می‌روند.

### گام ۲: بالا آوردن دیتابیس و API

```powershell
docker compose up -d --build
```

- اولین بار چند دقیقه طول می‌کشد (دریافت ایمیج Playwright حدود ۱.۵ گیگابایت).
- `db` با حجم دائمی `postgres_data` بالا می‌آید؛ پورت ۵۴۳۲ به بیرون منتشر نمی‌شود، پس با PostgreSQL محلی خودت (پورت ۵۴۳۳) تعارض ندارد.
- `api` روی `http://127.0.0.1:8000` بالا می‌آید:

```powershell
curl.exe http://127.0.0.1:8000/cars
```

### گام ۳: اجرای اسکرپر

یک اجرا (معادل `python -m app.scraper --once`):

```powershell
docker compose --profile scrape run --rm scraper --once
```

اجرای پیوسته تا اتمام صف:

```powershell
docker compose --profile scrape run --rm scraper
```

- `--headed` در کانتینر معنی ندارد (نمایشگری وجود ندارد) و مرورگر همیشه headless است.
- سقف ۵ اجرا در ساعت داخل کانتینر هم اعمال می‌شود؛ اگر پر باشد همان پیام «Next allowed run at …» چاپ می‌شود و هیچ اسلاتی مصرف نمی‌شود.
- داده‌ها در حجم `postgres_data` می‌مانند؛ `docker compose down` آن‌ها را پاک نمی‌کند.

### دیدن لاگ و داده

```powershell
docker compose logs -f api
docker compose exec db psql -U dubicars -d dubicars -c "select count(*) from cars;"
```

لاگ اسکرپر هم در `logs/scraper.log` روی خود ویندوز ذخیره می‌شود (bind mount) و پوشهٔ `blocked_pages/` برای صفحه‌های رد‌شده باقی می‌ماند.

### تغییر تنظیمات یا کد

- تغییر `.env`: `docker compose up -d --force-recreate` (اجرای بعدی `scraper` خودش `.env` را می‌خواند).
- تغییر کد: `docker compose up -d --build`.

### پاک‌سازی

```powershell
docker compose down            # کانتینرها می‌روند، داده می‌ماند
docker compose down -v         # دادهٔ دیتابیس هم پاک می‌شود (احتیاط)
```

### همان محدودیت‌ها، بدون استثنا

کانتینر هیچ کنترل امنیتی را دور نمی‌زند: نه Cloudflare، نه CAPTCHA، نه احراز هویت. اگر دوبی‌کارز ۴۰۳ بدهد، اجرا با همان پیام متوقف می‌شود و سقف ۵ اجرا در ساعت هم با `MAX_RUNS_PER_HOUR` بالاتر نمی‌رود.

---

## اجرا روی سرور Ubuntu 22.04

همان `docker-compose.yml` روی لینوکس هم کار می‌کند و حتی ساده‌تر است (ایمیج Playwright از پایه لینوکسی است). فقط Docker نصب می‌شود.

### پیش‌نیاز سخت‌افزاری

| منبع | حداقل | پیشنهادی |
| --- | --- | --- |
| RAM | ۲ گیگابایت (Chromium حداقل ~۱ گیگ می‌خواهد) | ۴ گیگابایت |
| CPU | ۲ vCPU | ۴ vCPU |
| دیسک | ۱۰ گیگابایت آزاد (ایمیج ~۱.۵G + Chromium + پستگرس) | ۲۰ گیگابایت |
| سیستم | Ubuntu 22.04 LTS (jammy) ۶۴ بیتی | — |

اگر RAM کمتر از ۲ گیگ است، یک `swap` دو گیگابایتی بساز، وگرنه Chromium وسط اجرا کشته می‌شود:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
```

### گام ۱: نصب Docker Engine

```bash
sudo apt update
sudo apt install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
```

بعد از `usermod` یک بار از سرور خارج و دوباره وارد شو (یا `newgrp docker`) و بررسی کن:

```bash
docker compose version
```

### گام ۲: انتقال پروژه

```bash
sudo mkdir -p /opt/dubicars && sudo chown $USER:$USER /opt/dubicars
cd /opt/dubicars
git clone <REPOSITORY_URL> .        # یا: scp dubicars_scraper_gaarazh.zip . && unzip dubicars_scraper_gaarazh.zip
cp .env.example .env
nano .env
```

در `.env` سرور، این‌ها را تنظیم کن:

```ini
MAX_LISTINGS_PER_RUN=30000
BATCH_SIZE=20
CONCURRENCY=4
REQUEST_DELAY_SECONDS=1
CHALLENGE_SETTLE_SECONDS=15
MAX_RUNS_PER_HOUR=5
POSTGRES_PASSWORD=یک-رمز-قوی
TZ=Asia/Tehran
```

`DATABASE_URL` را دست نزن (compose خودش به `db:5432` وصل می‌کند).

### گام ۳: اجرا

```bash
cd /opt/dubicars
docker compose up -d --build          # db + api
docker compose ps                     # هر دو باید Up (healthy) باشند
curl -s http://127.0.0.1:8000/cars | head -c 300
```

یک اجرای اسکرپر:

```bash
docker compose --profile scrape run --rm scraper --once
```

اجرای پیوسته داخل یک session پایدار:

```bash
tmux new -s scrape 'cd /opt/dubicars && docker compose --profile scrape run --rm scraper'
```

### گام ۴: اجرای زمان‌بندی‌شده (cron)

هر ۲۰ دقیقه یک اجرا (ساعت ۳ اجرا، زیر سقف ۵). سقف خودش جلوی اجرای اضافه را می‌گیرد و پیام می‌دهد.

```bash
crontab -e
```

```cron
*/20 * * * * cd /opt/dubicars && /usr/bin/docker compose --profile scrape run --rm scraper --once >> /var/log/dubicars-cron.log 2>&1
```

### گام ۵: دسترسی به API از بیرون (اختیاری)

روش پیشنهادی: API روی loopback بماند و nginx جلوی آن بنشیند.

```bash
sudo apt install -y nginx
sudo tee /etc/nginx/sites-available/dubicars >/dev/null <<'EOF'
server {
    listen 80;
    server_name api.example.com;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
EOF
sudo ln -s /etc/nginx/sites-available/dubicars /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d api.example.com
```

روش سریع (بدون nginx): در `.env` مقدار `API_BIND=0.0.0.0` را بگذار، بعد فقط برای IP خودت پورت را باز کن:

```bash
sudo ufw allow from YOUR.IP.ADD.RESS to any port 8000 proto tcp
```

پورت ۵۴۳۲ (پستگرس) هیچ‌وقت منتشر نمی‌شود و از بیرون در دسترس نیست.

### نگهداری

```bash
# لاگ
cd /opt/dubicars && docker compose logs -f api ; tail -f logs/scraper.log

# پشتیبان دیتابیس
docker compose exec db pg_dump -U dubicars dubicars > backup-$(date +%F).sql

# بازگردانی
cat backup-2026-12-02.sql | docker compose exec -T db psql -U dubicars -d dubicars

# به‌روزرسانی کد
git pull && docker compose up -d --build

# آزادکردن دیسک (ایمیج‌های قدیمی)
docker image prune -f
```

سرویس‌های `db` و `api` با `restart: unless-stopped` بعد از ری‌استارت سرور خودشان بالا می‌آیند. اسکرپر یک job یک‌باره است و با cron یا `tmux` اجرا می‌شود.

> در کانتینر `--headed` ممکن نیست (نمایشگر نیست) و مرورگر همیشه headless است. سقف ۵ اجرا در ساعت و احترام به بلاک Cloudflare هم روی سرور دقیقاً همان‌طور اعمال می‌شود.

---

## ۲. ساخت دیتابیس PostgreSQL

اگر PostgreSQL نصب است و `psql` در PATH قرار دارد، در PowerShell:

```powershell
# ورود به psql با کاربر postgres
psql -U postgres

# داخل psql:
CREATE USER dubicars WITH PASSWORD 'YOUR_STRONG_PASSWORD';
CREATE DATABASE dubicars OWNER dubicars;
\q
```

اگر پورت PostgreSQL را تغییر داده‌اید (مثلاً ۵۴۳۳)، همان پورت را در `DATABASE_URL` بنویسید.

رمز عبور را در کد ننویسید؛ فقط داخل فایل `.env` قرار می‌گیرد. فایل `.env` در `.gitignore` است.

---

## ۳. نصب گام‌به‌گام در PowerShell

همه دستورها از ریشه پروژه (`dubicars_scraper`) اجرا می‌شوند.

### ۳.۱. ساخت محیط مجازی

```powershell
cd C:\Users\MohamadHossein\Downloads\dubicars_scraper
python -m venv venv
```

اگر پوشه `venv` از قبل وجود دارد، این مرحله را تکرار نکنید.

### ۳.۲. فعال‌سازی محیط مجازی

PowerShell:

```powershell
.\venv\Scripts\Activate.ps1
```

اگر Windows Execution Policy اجازه نداد:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
```

CMD (جایگزین):

```bat
venv\Scripts\activate.bat
```

پس از فعال‌سازی، ابتدای خط فرمان `(venv)` دیده می‌شود.

### ۳.۳. نصب وابستگی‌ها

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### ۳.۴. نصب مرورگر Chromium پلی‌رایت

```powershell
python -m playwright install chromium
```

اگر ویندوز کتابخانه‌های لازم را کم داشت (به‌ندرت پیش می‌آید):

```powershell
python -m playwright install --with-deps chromium
```

### ۳.۵. تنظیم فایل `.env`

فایل نمونه را کپی کنید:

```powershell
Copy-Item .env.example .env
notepad .env
```

حداقل مقدار `DATABASE_URL` را درست کنید:

```env
DATABASE_URL=postgresql+psycopg://dubicars:YOUR_STRONG_PASSWORD@localhost:5432/dubicars
```

اگر در رمز عبور کاراکترهای `@ : / #` دارید، آن‌ها را URL-encode کنید (مثلاً `p@ss` می‌شود `p%40ss`).

> فایل `.env` موجود شما بازنویسی نشده است. کلیدهای قدیمی (`BASE_URL`، `START_PAGE`، `MAX_PAGES`) دیگر استفاده نمی‌شوند ولی وجودشان خطا ایجاد نمی‌کند.

### ۳.۶. ساخت/به‌روزرسانی جداول دیتابیس

```powershell
python -m app.migrations
```

این دستور idempotent است: جدول‌های تازه (`scrape_runs`، `scrape_tasks`) را می‌سازد و ستون‌های جدید `cars` را اضافه می‌کند. هیچ رکوردی حذف یا بازنویسی نمی‌شود و اجرای دوباره آن بی‌خطر است.

### ۳.۷. اجرای اسکرپر

اجرای واقعی (Chromium باز می‌شود به‌صورت headless). به‌طور پیش‌فرض **دسته‌دسته** (`BATCH_SIZE=10`) و **پیوسته** کار می‌کند: بعد از هر دسته سراغ دسته‌ی بعدی می‌رود و بعد از پایان یک اجرا، اجرای مجاز بعدی را شروع می‌کند؛ در صورت رسیدن به سقف ۵ اجرا در ساعت تا پنجره‌ی بعدی صبر می‌کند:

```powershell
python -m app.scraper
```

حالت‌های مفید:

```powershell
# فقط کشف آدرس‌ها از sitemap و پر کردن صف، بدون باز کردن مرورگر
python -m app.scraper --discover-only --limit 5

# محدود کردن تعداد آگهی این اجرا
python -m app.scraper --limit 10

# تغییر اندازه‌ی دسته (پیش‌فرض ۱۰)
python -m app.scraper --batch-size 20

# فقط یک اجرای مجاز، بدون ادامه‌ی خودکار
python -m app.scraper --once

# توقف پیوسته بعد از N اجرای مجاز
python -m app.scraper --max-runs 5

# اجرای مرورگر با پنجره قابل مشاهده (برای عیب‌یابی)
python -m app.scraper --headed --limit 2

# نادیده گرفتن اجرای نیمه‌تمام و شروع اجرای تازه
python -m app.scraper --no-resume
```

### ۳.۸. اجرای API

```powershell
uvicorn app.api:app --host 127.0.0.1 --port 8000 --reload
```

### ۳.۹. باز کردن مستندات Swagger

در مرورگر:

```text
http://127.0.0.1:8000/docs
```

مسیرهای موجود:

| متد | مسیر | توضیح |
| --- | --- | --- |
| GET | `/health` | سلامت سرویس و اتصال دیتابیس |
| GET | `/cars` | فهرست خودروها با فیلتر و صفحه‌بندی |
| GET | `/cars/{id}` | جزئیات یک خودرو همراه با `specifications` و `raw_data` |
| GET | `/docs` | Swagger UI |
| GET | `/openapi.json` | OpenAPI schema |

نمونه فیلترها:

```text
http://127.0.0.1:8000/cars?make=Toyota&model=Land%20Cruiser&year_from=2018&year_to=2022&price_from=50000&price_to=250000&limit=20&offset=0
```

تعداد کل نتایج در هدر `X-Total-Count` برگردانده می‌شود. ساختار پاسخ‌های قبلی حفظ شده است.

---

## ۴. تنظیمات `.env`

| کلید | پیش‌فرض | توضیح |
| --- | --- | --- |
| `DATABASE_URL` | — | رشته اتصال PostgreSQL (اجباری) |
| `SITEMAP_INDEX_URL` | `https://www.dubicars.com/sitemap.xml` | ایندکس sitemap |
| `SITEMAP_INCLUDE_PATTERNS` | `car-listings,used-cars` | فایل‌های sitemap مرتبط |
| `SITEMAP_EXCLUDE_PATTERNS` | `-ar-,dealers,new-cars,general` | فایل‌های sitemap نامرتبط |
| `MAX_RUNS_PER_HOUR` | `5` | سقف اجرا در ساعت (بیشتر از ۵ به ۵ محدود می‌شود) |
| `BATCH_SIZE` | `10` | تعداد آگهی در هر دسته (هر دسته در یک تراکنش ذخیره می‌شود) |
| `MAX_LISTINGS_PER_RUN` | `1000` | سقف آگهی در هر اجرا (تنظیم اصلی برای حجم ساعتی) |
| `REQUEST_DELAY_SECONDS` | `4` | تأخیر بین دو بارگذاری صفحه (۴ ثانیه ≈ ۹۰۰ آگهی در ساعت) |
| `PAGE_TIMEOUT_MS` | `45000` | تایم‌اوت ناوبری |
| `HEADLESS` | `true` | حالت بی‌پنجره Chromium |
| `USER_AGENT` | — | شناسه ربات و ایمیل/سایت تماس واقعی |
| `JSONLD_WAIT_MS` | `8000` | انتظار اضافی برای محتوای جاوااسکریپتی |
| `CHALLENGE_SETTLE_SECONDS` | `15` | مدت انتظار منفعل تا پایان خودکار صفحهٔ «Just a moment...» پیش از گزارش خطای دسترسی (`0` = گزارش فوری) |
| `BLOCK_DUMP_HTML` | `true` | ذخیرهٔ HTML صفحهٔ ردشده در `blocked_pages/` برای عیب‌یابی |
| `CONCURRENCY` | `1` | تعداد تب‌های موازی در یک اجرا (۱ تا ۸)؛ نرخ = CONCURRENCY ÷ REQUEST_DELAY_SECONDS |

### سریع‌ترین حالت مجاز

بعد از allowlist (یا اجازهٔ کتبی دوبی‌کارز) این ترکیب کل کاتالوگ (~۲۸هزار آگهی) را در یک یا دو اجرا می‌خواند:

```
MAX_RUNS_PER_HOUR=5
MAX_LISTINGS_PER_RUN=30000
BATCH_SIZE=20
CONCURRENCY=4
REQUEST_DELAY_SECONDS=1
```

یعنی حدود ۴ درخواست در ثانیه (≈ ۱۴٬۴۰۰ آگهی در ساعت). بدون allowlist همان یک صفحهٔ اول با چالش Cloudflare برمی‌گردد، هر تعداد تب که باشد؛ به همین دلیل `CONCURRENCY` پیش‌فرض ۱ است.
| `RESUME_ENABLED` | `true` | ادامه اجرای نیمه‌تمام |
| `STALE_RUN_MINUTES` | `15` | تشخیص اجرای مرده بر اساس ضربان |
| `LOG_LEVEL` | `INFO` | سطح لاگ |
| `LOG_FILE` | `scraper.log` | فایل لاگ |

---

## ۵. محدودیت ۵ اجرا در ۶۰ دقیقه

- محدودیت در جدول `scrape_runs` و در PostgreSQL ذخیره می‌شود؛ با ری‌استارت برنامه یا اجرای هم‌زمان چند پروسه از بین نمی‌رود و به حافظه وابسته نیست.
- «اجرا» در لحظه‌ای شمرده می‌شود که اسکرپ واقعاً آغاز شود (ثبت رکورد اجرا)، نه هنگام باز شدن برنامه یا خواندن تنظیمات.
- بررسی و ثبت اجرا داخل یک تراکنش با `pg_advisory_xact_lock` انجام می‌شود تا دو پروسه هم‌زمان نتوانند سقف را رد کنند.
- اگر اجرایی در حال انجام باشد (ضربان تازه)، اجرای هم‌زمان دوم رد می‌شود.
- ادامه یک اجرای قطع‌شده، «اجرای جدید» حساب نمی‌شود؛ زمان شروع اصلی حفظ می‌شود و همان سهم قبلی مصرف می‌شود.
- در صورت رسیدن به سقف، زمان مجاز بعدی چاپ و برنامه با کد خروج `0` به‌صورت تمیز خارج می‌شود:

```text
run limit reached (5/5 runs inside the last 60 minutes). Next allowed run at 2026-11-29 17:33:14 +0330 (2026-11-29T14:03:14+00:00)
```

### ۵.۱. سقف ۵ اجرا، سقف «تعداد آگهی» نیست

- محدودیت مجوز، **تعداد اجرا** در ساعت است، نه تعداد آگهی. یک اجرا می‌تواند صدها یا هزاران آگهی بخواند.
- بنابراین برای رسیدن به حجم بالا، `MAX_LISTINGS_PER_RUN` را بالا ببرید، نه `MAX_RUNS_PER_HOUR` را (که بیش از ۵ پذیرفته نمی‌شود).
- حجم ساعتی عملاً از تأخیر بین صفحه‌ها تعیین می‌شود:

```text
listings/hour ≈ 3600 / REQUEST_DELAY_SECONDS

MAX_LISTINGS_PER_RUN=1000 + REQUEST_DELAY_SECONDS=4    -> 1000 صفحه ≈ 67 دقیقه در هر اجرا ≈ 900 آگهی/ساعت
MAX_LISTINGS_PER_RUN=1000 + REQUEST_DELAY_SECONDS=3.6  -> دقیقاً ≈ 1000 آگهی/ساعت
```

- هر اجرا در شروع، سقف عملی خودش را در لاگ چاپ می‌کند:

```text
throughput: up to ~900 listing(s)/hour at 4.0s delay (one run reads up to 1000; the 5 run(s)/hour cap is unchanged)
```

- نکته مهم: بالا بردن این عدد، محدودیت Cloudflare را برطرف نمی‌کند؛ تا زمانی که دسترسی IP شما مجاز نشود، هر اجرا پس از یکی‌دو آگهی متوقف می‌شود (بخش ۱۲).

### ۵.۲. اجرای دسته‌ای (batch) و پیوسته (continuous)

اسکرپر دیگر آگهی‌به‌آگهی ذخیره نمی‌کند و بعد از یک دسته هم نمی‌ایستد:

- آگهی‌ها **دسته‌دسته** خوانده و تجزیه می‌شوند (`BATCH_SIZE`، پیش‌فرض ۱۰).
- هر دسته در **یک تراکنش** نوشته می‌شود: یک کوئری برای یافتن رکوردهای موجود، یک `flush` و یک `commit`؛ بنابراین نه آگهی تکراری ساخته می‌شود و نه داده‌ی خالی روی مقدار موجود می‌نشیند.
- بلافاصله بعد از هر دسته، دسته‌ی بعدی از صف خوانده می‌شود و همین‌طور تا وقتی صف تمام شود یا سقف `MAX_LISTINGS_PER_RUN` پر شود.
- بعد از پایان یک اجرا، خودِ برنامه اجرای مجاز بعدی را شروع می‌کند و اگر به سقف ۵ اجرا در ساعت برسد، **تا پنجره‌ی بعدی صبر می‌کند و خودکار ادامه می‌دهد** (بدون دخالت دستی).
- صف از جدول `scrape_tasks` خوانده می‌شود و هر آگهی فقط یک بار در هر اجرا پردازش می‌شود؛ آگهی‌های دیده‌شده هم به‌روزرسانی می‌شوند، نه تکراری.

```powershell
# پیش‌فرض: پیوسته - دسته‌های ۱۰تایی و اجراهای پشت‌سرهم تا پایان صف
python -m app.scraper --headed

# فقط یک اجرای مجاز (رفتار قبلی)
python -m app.scraper --headed --once

# اندازه‌ی دسته و سقف اجراها را موقتاً تغییر بده
python -m app.scraper --headed --batch-size 20 --max-runs 3
```

لاگ هر دسته، جمع‌بندی اجرا و جمع‌بندی کل نشست را نشان می‌دهد:

```text
batch 3: fetching 10 listing(s) | run totals: processed=20 new=18 updated=2 skipped=0 failed=0 batches=3
batch 3 saved in one transaction: 10 listing(s) | run totals: processed=30 new=27 updated=3 skipped=0 failed=0 batches=3
continuous mode: starting the next run | session totals: processed=30 new=27 updated=3 skipped=0 failed=0 batches=3
```

توقف: `Ctrl+C` یا `--max-runs N`. اگر منبع دسترسی را رد کند (۴۰۳/چالش)، اجرا مثل قبل متوقف می‌شود و آگهی‌های خوانده‌شده‌ی همان دسته از دست نمی‌روند.

برای دیدن وضعیت پنجره لغزان:

```powershell
python -c "from app.database import SessionLocal; from app.limiter import runs_summary; import json; print(json.dumps(runs_summary(SessionLocal), indent=2))"
```

---

## ۶. منبع آدرس آگهی‌ها (Sitemap)

- ایندکس `sitemap.xml` در زمان اجرا خوانده می‌شود؛ فهرست فایل‌ها ثابت‌کدنویسی نشده است.
- فایل‌های مرتبط بر اساس نام انتخاب می‌شوند (`car-listings`، `used-cars`) و نسخه‌های عربی، صفحه نمایندگی‌ها، خودروهای نو و صفحات عمومی کنار گذاشته می‌شوند.
- آدرس‌های آگهی از `sitemap-car-listings-1.xml` استخراج می‌شوند (در زمان نوشتن این نسخه: ۲۸٫۲۷۶ آدرس).
- فقط آدرس‌هایی پذیرفته می‌شوند که با دامنه مجاز و الگوی آگهی مطابقت دارند:

```text
https://www.dubicars.com/<slug>-<source_id>.html
```

مثال: `https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html`

صفحات دسته‌بندی (مثل `/dubai/used/ferrari/year-2004`)، دامنه‌های دیگر، مسیرهای بدون `source_id` و فایل‌های ایستا رد می‌شوند. درخواست به صفحه جست‌وجو یا صفحه‌بندی دسته‌بندی انجام نمی‌شود.

---

## ۷. داده‌های استخراج‌شده

ترتیب اولویت: **JSON-LD** → **Open Graph** → **سلکتورهای HTML / جدول مشخصات**.

| فیلد | ستون دیتابیس |
| --- | --- |
| آدرس آگهی (یکتا) | `listing_url` |
| شناسه آگهی | `source_id` |
| عنوان | `title` |
| برند / مدل / سال | `make` / `model` / `year` |
| قیمت و واحد پول | `price` / `currency` |
| کارکرد (کیلومتر) | `mileage_km` |
| گیربکس | `transmission` |
| سوخت | `fuel_type` |
| بدنه | `body_type` |
| رنگ بیرون / داخل | `exterior_color` / `interior_color` |
| حجم موتور | `engine_capacity` |
| تعداد سیلندر | `cylinders` |
| قدرت (اسب بخار) | `horsepower` |
| جدول مشخصات | `specifications` (JSON) |
| توضیحات | `description` |
| موقعیت | `location` |
| اطلاعات نمایشگاه | `dealer_name` / `dealer_phone` / `dealer_info` |
| آدرس تصاویر | `image_urls` (JSON؛ فقط URL، بدون دانلود) |
| تاریخ انتشار آگهی | `published_at` |
| وضعیت آگهی | `listing_status` (تنها وقتی قابل تشخیص مطمئن باشد) |
| داده خام | `raw_data` (JSON-LD، مشخصات، متادیتا) |
| زمان‌ها | `first_seen_at` / `last_seen_at` / `last_checked_at` |

نکات پیاده‌سازی:

- JSON-LD به‌صورت آرایه، `@graph`، `Vehicle`/`Car`/`Product` و `Offer`/`AggregateOffer` پشتیبانی می‌شود.
- تصاویر از `src`، `data-src`، `data-original`، `data-lazy-src`، `srcset` (بزرگ‌ترین نسخه)، `og:image`، `twitter:image`، `ImageObject` و پس‌زمینه‌های CSS خوانده می‌شوند؛ لوگو/آیکن/placeholder حذف می‌شود.
- کارکرد بر حسب مایل، در صورت مشخص بودن واحد، به کیلومتر تبدیل می‌شود.
- واحد پول فقط از خود صفحه خوانده می‌شود. دوبی‌کارز بسته به انتخاب بازدیدکننده قیمت را به USD، AED یا SAR نشان می‌دهد؛ بنابراین هیچ واحدی حدس زده نمی‌شود و در نبود مقدار، `NULL` می‌ماند.
- تصاویر ابتدا از گالری خود آگهی (`li.carImageItem`) خوانده می‌شوند؛ در این حالت لوگو، پرچم، آیکن‌ها و بنرهای صفحه نادیده گرفته می‌شوند و تصویر تکراری در چند اندازه، یک بار ذخیره می‌شود.
- `listing_status` فقط از `availability` معتبر یا نشان sold/reserved خوانده می‌شود.

---

## ۸. به‌روزرسانی، جلوگیری از تکرار و ادامه اجرا

- `listing_url` یکتاست؛ آگهی تکراری ساخته نمی‌شود.
- در به‌روزرسانی، مقدارهای جدید غیرخالی جای مقدارهای قدیمی را می‌گیرند و **هیچ‌گاه مقدار موجود با `NULL` یا رشته خالی پاک نمی‌شود**.
- فهرست تصاویر ادغام می‌شود (تصاویر قبلی حفظ می‌شوند).
- `first_seen_at` فقط یک بار تنظیم می‌شود؛ `last_seen_at` و `last_checked_at` در هر بازدید موفق به‌روزرسانی می‌شوند.
- هیچ رکوردی به‌صورت خودکار حذف نمی‌شود.
- پیشرفت هر آگهی در جدول `scrape_tasks` و در همان تراکنش ذخیره آگهی ثبت می‌شود؛ قطع برق یا بستن برنامه باعث از دست رفتن کل اجرا نمی‌شود.
- در اجرای بعدی، آگهی‌های `pending` همان اجرا ادامه داده می‌شوند و آگهی‌های انجام‌شده دوباره خوانده نمی‌شوند.
- خطای یک آگهی (timeout، ۴۰۴، خطای تجزیه) فقط همان آگهی را `failed` می‌کند؛ بقیه ادامه می‌یابند و آدرس‌های ناموفق در لاگ ثبت می‌شوند.
- اولویت انتخاب آگهی‌های هر اجرا: آگهی‌های دیده‌نشده، سپس قدیمی‌ترین `last_checked_at`.

---

## ۹. لاگ‌ها

لاگ هم روی کنسول و هم در `scraper.log` نوشته می‌شود:

- شروع و پایان اجرا و مدت آن
- وضعیت محدودکننده (چند اجرا از ۵ استفاده شده)
- کشف sitemap و تعداد فایل‌ها
- تعداد آدرس‌های کشف‌شده
- تعداد آگهی جدید / به‌روزشده / بدون تغییر / ناموفق
- آدرس‌های ناموفق
- خطاهای دیتابیس و مرورگر

مشاهده زنده لاگ در PowerShell:

```powershell
Get-Content .\scraper.log -Tail 50 -Wait
```

### کدهای خروج

| کد | معنی |
| --- | --- |
| `0` | موفق، یا رد شدن به‌دلیل محدودیت (با چاپ زمان مجاز بعدی) |
| `1` | خطای دیتابیس یا sitemap |
| `2` | مسدود شدن دسترسی (۴۰۱/۴۰۳/۴۲۹/۵۰۳ یا صفحه چالش) — بدون هیچ تلاش برای دور زدن |
| `130` | توقف با Ctrl+C (اجرا `interrupted` می‌شود و قابل ادامه است) |

---

## ۱۰. ساختار پروژه

```text
dubicars_scraper/
├─ app/
│  ├─ config.py          # تنظیمات از .env
│  ├─ database.py        # engine، session، بررسی اتصال
│  ├─ migrations.py      # مهاجرت ایمن و idempotent
│  ├─ models.py          # Car، ScrapeRun، ScrapeTask
│  ├─ parse.py           # تجزیه JSON-LD/OG/HTML
│  ├─ sitemap.py         # کشف sitemap و اعتبارسنجی آدرس
│  ├─ limiter.py         # محدودیت ۵ اجرا در ساعت
│  ├─ repository.py      # upsert ایمن، صف پیشرفت
│  ├─ scraper.py         # اجرای اصلی (Playwright)
│  ├─ logging_setup.py   # پیکربندی لاگ
│  └─ api.py             # FastAPI
├─ tests/                # pytest + fixtureهای HTML/XML
├─ .env.example
├─ requirements.txt
├─ pytest.ini
└─ README.md
```

---

## ۱۱. تست‌های خودکار

```powershell
python -m pytest
```

تست‌ها از SQLite در حافظه و fixtureهای HTML/XML استفاده می‌کنند و به اینترنت یا دیتابیس واقعی نیاز ندارند:

- تجزیه sitemap index و urlset، انتخاب فایل‌های مرتبط، اعتبارسنجی آدرس آگهی
- تجزیه JSON-LD (آرایه، `@graph`، `AggregateOffer`)، Open Graph و سلکتورهای HTML
- استخراج تمام فیلدهای خودرو، جدول مشخصات و اطلاعات نمایشگاه
- استخراج تصاویر (lazy، `srcset`، متادیتا، حذف تکراری)
- جلوگیری از تکرار آگهی، به‌روزرسانی بدون پاک‌کردن مقادیر، ادغام تصاویر، زمان‌ها
- محدودکننده ۶۰ دقیقه غلتان، پایداری پس از ری‌استارت، جلوگیری از اجرای هم‌زمان، ادامه اجرا
- مهاجرت ستون‌های جدید روی جدول قدیمی `cars` بدون از دست دادن داده

---

## ۱۲. عیب‌یابی

### خطای `DATABASE_URL` یا اتصال

```text
Cannot connect to PostgreSQL. Check DATABASE_URL in .env (...) and that the server is running.
```

- سرویس PostgreSQL را بررسی کنید: `Get-Service *postgres*`
- پورت و نام دیتابیس را در `.env` کنترل کنید.
- اگر رمز شامل `@` است، آن را `%40` بنویسید.

### مسدود شدن دسترسی (۴۰۳ / صفحه «Just a moment...»)

رفتار مشاهده‌شده در تاریخ ۱۴۰۵/۰۹/۰۸ (۲۰۲۶-۱۱-۲۹) روی همین شبکه:

| حالت | نتیجه |
| --- | --- |
| `curl` با User-Agent مرورگر | `403` |
| Chromium بدون پنجره (`HEADLESS=true`) | `403` و صفحه «Just a moment...» |
| Chromium با پنجره (`HEADLESS=false` یا `--headed`) | اولین صفحه `200` و داده کامل؛ پس از یک یا دو صفحه، دوباره چالش Cloudflare |

هنگام دیدن صفحهٔ «Just a moment...»، اسکریپت تا `CHALLENGE_SETTLE_SECONDS` ثانیه صبر می‌کند تا خودِ Cloudflare تصمیم بگیرد و صفحه عوض شود؛ هیچ کلیک، حل کپچا، تغییر هدر یا مکانیزم پنهان‌سازی انجام نمی‌شود. اگر صفحه عوض نشد، همان خطای دسترسی گزارش و اجرا متوقف می‌شود و HTML صفحهٔ ردشده (در صورت `BLOCK_DUMP_HTML=true`) در `blocked_pages/` ذخیره می‌شود.

نکتهٔ مهم دربارهٔ سرعت: طبق `robots.txt` خودِ دوبی‌کارز، صفحات آگهی و صفحات جست‌وجو مجاز هستند ولی مسیرهای `/api`, `/search`, `/ajax`, `/webapp` صریحاً ممنوع شده‌اند. مسیر `/api/v1/search` داده را به‌صورت JSON و بسیار سریع برمی‌گرداند، اما چون در `robots.txt` مسدود شده است این پروژه از آن استفاده نمی‌کند؛ درخواست رسمی API/فید از دوبی‌کارز تنها راه سریع و مجاز است.

یعنی مانع اصلی، تشخیص «مرورگر خودکار بدون پنجره» و نرخ درخواست است، نه لغو دسترسی. برنامه در این حالت اجرا را متوقف می‌کند، علت را در لاگ می‌نویسد و با کد خروج `2` خارج می‌شود.

کارهای مجاز و مؤثر:

1. اجرا با `--headed` یا `HEADLESS=false` در `.env` (مرورگر معمولی، بدون هیچ مکانیزم دور زدن).
2. افزایش `REQUEST_DELAY_SECONDS` و کاهش `MAX_LISTINGS_PER_RUN` (مثلاً ۵ تا ۱۰ آگهی در هر اجرا).
3. مکاتبه با دوبی‌کارز برای allowlist کردن IP/دامنه یا دریافت کلید API؛ این تنها راه پایدار برای اجرای بدون مرورگر و در حجم بالا است.

هیچ افزونه stealth، سرویس حل CAPTCHA یا تلاش برای فریب Cloudflare در پروژه وجود ندارد و نباید اضافه شود. اگر صفحه چالش نیاز به تأیید انسانی دارد، همان‌جا متوقف شوید.

### خطای `Executable doesn't exist ... chromium`

```powershell
python -m playwright install chromium
```

### اجرای قبلی «در حال اجرا» مانده است

اگر برنامه به‌صورت غیرعادی بسته شده باشد، پس از `STALE_RUN_MINUTES` (پیش‌فرض ۱۵ دقیقه) اجرای بعدی آن را مرده تشخیص می‌دهد و ادامه می‌دهد. برای بررسی دستی:

```powershell
python -c "from app.database import SessionLocal; from app.models import ScrapeRun; from sqlalchemy import select; db=SessionLocal(); [print(r.id, r.status, r.started_at, r.heartbeat_at) for r in db.scalars(select(ScrapeRun).order_by(ScrapeRun.id.desc()).limit(10))]"
```

---

## ۱۳. وضعیت راستی‌آزمایی (مهم)

- ✅ تست‌های خودکار: ۸۳ تست (parser، sitemap، تصاویر، دیتابیس، limiter، resume، migration، API serializer، محافظ دسترسی) — همه با fixture، بدون تماس با سایت.
- ✅ کشف sitemap روی سایت واقعی: ۱۴ فایل در ایندکس، ۳ فایل مرتبط، ۲۸٫۲۷۶ آدرس آگهی معتبر.
- ✅ مهاجرت روی PostgreSQL محلی همین پروژه: `cars` از ۲۰ به ۳۲ ستون رسید و جدول‌های `scrape_runs` و `scrape_tasks` ساخته شدند (بدون حذف داده).
- ✅ API روی PostgreSQL واقعی: `/health`، `/cars` (با فیلترها و `X-Total-Count`)، `/cars/{id}`، `/docs`.
- ✅ **استخراج از یک صفحه واقعی آگهی** (با مرورگر پنجره‌دار) بررسی شد: عنوان، برند/مدل از جدول مشخصات، سال، قیمت و واحد پول، کارکرد، گیربکس، سوخت، بدنه، رنگ‌ها، موقعیت، شماره آگهی، ۷ تصویر گالری بدون لوگو/بنر، نام فروشنده، وضعیت آگهی. فیلدهایی که واقعاً روی صفحه نبودند (حجم موتور، قدرت) خالی ماندند.
- ❌ اجرای بدون پنجره (`HEADLESS=true`) با چالش Cloudflare متوقف می‌شود؛ برای اجرای واقعی از `HEADLESS=false`/`--headed` استفاده کنید یا از دوبی‌کارز allowlist بگیرید.
- ❌ استخراج در **حجم بالا** تست نشده است: Cloudflare پس از یکی-دو صفحه، مرورگر را دوباره چالش می‌کند؛ بنابراین پوشش کامل ۲۸ هزار آگهی بدون allowlist از سوی دوبی‌کارز انتظار نرود.
- ❌ رفتار سقف ۵ اجرا در برابر چند پروسه هم‌زمان روی PostgreSQL واقعی به‌صورت بارگذاری هم‌زمان تست نشده است (منطق قفل advisory در تست‌های واحد با SQLite پوشش داده نمی‌شود؛ فقط مسیر منطقی تست شده است).

---

## ۱۴. یادداشت حقوقی

استفاده از این برنامه فقط در چارچوب مجوز کتبی دوبی‌کارز برای Gaarazh.ir مجاز است. سقف ۵ اجرا در ساعت در کد اعمال شده است و تغییر آن تخلف از توافق است. حقوق تصاویر و محتوا متعلق به دوبی‌کارز است؛ در نمایش، منبع (DubiCars) ذکر شود.
#   s c r a p - s o m e - s h i i i i s h 
 
 
