# ربات تلگرام مدیریت موجودی منوی خانه هیران

این ربات روی سرور/VPS خارجی اجرا می‌شود و به ادمین‌های مجاز اجازه می‌دهد با منوی دکمه‌ای (Inline Keyboard) وضعیت هر آیتم منو را بین **✅ موجود** (`over: false`) و **❌ پایان سرویس** (`over: true`) تغییر دهند.

## چطور خودکار روی سایت اعمال می‌شود؟

1. در ربات روی هر آیتم کلیک می‌کنید.
2. ربات آخرین نسخه ریپازیتوری را از GitHub می‌گیرد، فقط خط `over:` همان آیتم را در `content/fa/menu/items/*.md` تغییر می‌دهد و مستقیم روی شاخه `main` کامیت و `push` می‌کند.
3. کرون‌جاب `scripts/server-build.sh --if-changed` روی سرور سایت تغییر جدید را تشخیص می‌دهد، Hugo را بیلد می‌کند و سایت به‌صورت خودکار آپدیت می‌شود.

---

## پیش‌نیازها (۵ دقیقه)

### ۱. ساخت ربات در تلگرام
1. در تلگرام به `@BotFather` پیام دهید و دستور `/newbot` را بزنید.
2. نام و یوزرنیم ربات را انتخاب کنید و **Bot Token** را کپی کنید.

### ۲. ساخت توکن دسترسی به GitHub (پیشنهادی)
1. وارد GitHub شوید: **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. در بخش **Repository access** گزینه **Only select repositories** را بزنید و فقط `behdad222/resturant` را انتخاب کنید.
3. در بخش **Permissions → Repository permissions**:
   - **Contents**: روی **Read and write** بگذارید.
4. روی **Generate token** بزنید و توکن را کپی کنید (`github_pat_...`).

*(به‌جای توکن، می‌توانید از SSH Deploy Key با دسترسی Write روی ریپازیتوری هم استفاده کنید.)*

### ۳. پیدا کردن آیدی عددی تلگرام خودتان
می‌توانید بعد از اجرای ربات دستور `/myid` را به ربات بفرستید تا آیدی عددی شما را نمایش دهد، یا از `@userinfobot` بگیرید.

---

## نصب و اجرا روی VPS خارجی

### روش ۱: نصب مستقیم با systemd (پیشنهادی)

```bash
# 1. کلون کردن پروژه (یا کپی پوشه telegram-bot روی VPS)
git clone https://github.com/behdad222/resturant.git /opt/hiran-bot-src
cd /opt/hiran-bot-src/telegram-bot

# 2. ساخت فایل تنظیمات
cp .env.example .env
nano .env
```

مقادیر زیر را داخل `.env` پر کنید:
```env
TELEGRAM_BOT_TOKEN=توکن_بات‌فادر
ADMIN_USER_IDS=آیدی_عددی_شما
GITHUB_REPO_URL=https://github.com/behdad222/resturant.git
GITHUB_BRANCH=main
GITHUB_TOKEN=توکن_گیت‌هاب
```

*(اگر می‌خواهید چند نفر دسترسی داشته باشند، آیدی‌ها را با کاما جدا کنید: `ADMIN_USER_IDS=123456789,987654321`)*

سپس اسکریپت نصب را اجرا کنید:
```bash
chmod +x setup.sh
./setup.sh
```

این اسکریپت به‌صورت خودکار virtualenv می‌سازد، پکیج‌ها را نصب می‌کند و سرویس systemd به نام `hiran-menu-bot` را فعال و اجرا می‌کند (با ری‌استارت خودکار پس از ریبوت سرور).

برای دیدن لاگ‌ها:
```bash
journalctl -u hiran-menu-bot -f
```

---

### روش ۲: اجرا با Docker Compose

```bash
cd telegram-bot
cp .env.example .env
nano .env
docker compose up -d --build
```

برای دیدن لاگ‌ها:
```bash
docker compose logs -f
```

---

## دستورات ربات در تلگرام
- `/start` یا `/menu`: نمایش لیست دسته‌بندی‌ها و آمار لحظه‌ای آیتم‌های موجود و پایان سرویس
- `/myid`: نمایش آیدی عددی تلگرام (برای اضافه کردن ادمین جدید به `ADMIN_USER_IDS`)
