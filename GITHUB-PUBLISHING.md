# انتشار پروژه روی GitHub

این راهنما همه چیزهایی را که برای ساختن یک مخزن تمیز، امن و حرفه‌ای روی
GitHub لازم دارید توضیح می‌دهد. دستورها برای Arch Linux و Omarchy یکسان‌اند.

> مخزن محلی در همین پوشه آماده شده است (`git init` انجام شده و فایل‌ها stage
> شده‌اند). فقط هویت Git را تنظیم کنید، commit بزنید و push کنید.

---

## ۱. چه چیزی منتشر می‌شود و چه چیزی هرگز

**منتشر می‌شود:** کد، تست‌ها، مستندات، فایل‌های systemd، شورتکات دسکتاپ،
اسکریپت‌های نصب، نمونه پیکربندی و CI.

**هرگز commit نکنید:**

| فایل / داده | دلیل |
|---|---|
| `config/lncc.toml` | مسیرهای شخصی، رمز هات‌اسپات، URL اشتراک |
| `var/`, `*.db`, `*.db-wal` | تاریخچه دستگاه‌ها و شمارنده‌ها |
| `*.log` | ممکن است اطلاعات شبکه داشته باشد |
| `psk`, `session-secret`, `*.secret` | رمز و کلید |
| `dist/*.zip` | خروجی ساخت (در Release آپلود شود، نه در مخزن) |
| `.venv/` | محیط پایتون |
| بکاپ‌ها (`lncc-working-backup-*.tar.zst`) | شامل رمزهای Wi-Fi |

`.gitignore` این موارد را پوشش می‌دهد. قبل از هر push بررسی کنید:

```bash
git status --short
git check-ignore -v config/lncc.toml var/lncc.db
```

## ۲. پیش‌نیازها

```bash
# Arch / Omarchy
sudo pacman -S --needed git github-cli

# حساب GitHub لازم است: https://github.com/signup
git --version
gh --version
```

اگر `gh` را نمی‌خواهید، همه کارها از وب‌سایت GitHub هم انجام‌شدنی است.

## ۳. هویت Git (یک‌بار برای همیشه)

ایمیل و نامی که در commit‌ها ثبت می‌شود:

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
# اختیاری: شاخه پیش‌فرض
git config --global init.defaultBranch main
```

> اگر نمی‌خواهید ایمیل واقعی‌تان عمومی شود، از ایمیل `noreply` گیت‌هاب استفاده
> کنید: `12345678+YOUR_USERNAME@users.noreply.github.com`.

## ۴. ورود به GitHub

```bash
gh auth login
```

گزینه‌ها: `GitHub.com` → `SSH` (یا `HTTPS`) → `Login with a web browser`.
اگر SSH را انتخاب کردید و کلید ندارید:

```bash
ssh-keygen -t ed25519 -C "you@example.com"      # Enter, Enter, Enter
gh ssh-key add ~/.ssh/id_ed25519.pub --title "Arch $(hostname)"
```

## ۵. ساختن مخزن

### روش الف: از همین ترمینال (ساده‌ترین)

```bash
cd ~/local-network-control-center   # این پوشه
git status
git commit -m "Initial commit: Local Network Control Center 1.2.0"
gh repo create local-network-control-center \
  --public \
  --source=. \
  --remote=origin \
  --description "Local-first home network dashboard for Arch Linux: devices, bandwidth, hotspot, Hiddify bypass mode" \
  --push
```

`--public` را به `--private` تغییر دهید اگر می‌خواهید خصوصی باشد.

### روش ب: از وب‌سایت GitHub

1. https://github.com/new
2. نام: `local-network-control-center` (یا هر نامی)
3. Public/Private را انتخاب کنید، **بدون** README، .gitignore یا License چون خودشان در پروژه هستند.
4. Create repository.

بعد:

```bash
cd ~/local-network-control-center
git remote add origin git@github.com:YOUR_USERNAME/local-network-control-center.git
# یا برای HTTPS:
# git remote add origin https://github.com/YOUR_USERNAME/local-network-control-center.git
git push -u origin main
```

## ۶. بعد از push

در صفحه مخزن:

- **About** → description و topics:
  `arch-linux`, `omarchy`, `kde-plasma`, `fastapi`, `network-monitoring`,
  `hotspot`, `hostapd`, `nftables`, `hiddify`, `privacy`, `persian`
- **Settings → Security** → فعال کردن Private vulnerability reporting
  (SECURITY.md از آن استفاده می‌کند).
- **Branches** → محافظت از `main`: Require a pull request، Require status checks (CI).
- **Actions** → اولین اجرای workflow را ببینید (`CI` با ۳ نسخه پایتون).
- **Releases** → ساخت نسخه:

```bash
git tag -a v1.2.0 -m "LNCC 1.2.0"
git push origin v1.2.0
gh release create v1.2.0 \
  dist/local-network-control-center-1.2.0.zip \
  --title "LNCC 1.2.0" \
  --notes-file CHANGELOG.md
```

## ۷. نشان (badge) CI در README

بعد از اولین اجرای CI، این را بالای README اضافه کنید:

```markdown
[![CI](https://github.com/YOUR_USERNAME/local-network-control-center/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_USERNAME/local-network-control-center/actions/workflows/ci.yml)
```

## ۸. اگر اشتباهاً رمزی commit شد

1. **فوراً آن رمز را باطل/عوض کنید** (رمز Wi-Fi، URL اشتراک، توکن). فقط حذف فایل کافی نیست.
2. تاریخچه را پاک کنید:

```bash
pipx install git-filter-repo   # یا sudo pacman -S git-filter-repo
git filter-repo --path config/lncc.toml --invert-paths
git push --force
```

3. اگر مخزن عمومی بود، فرض کنید رمز لو رفته است.

## ۹. عیب‌یابی

| خطا | راه‌حل |
|---|---|
| `Permission denied (publickey)` | `ssh -T git@github.com` را تست کنید؛ کلید را با `gh ssh-key add` اضافه کنید |
| `Author identity unknown` | بخش ۳ (هویت Git) را انجام دهید |
| `remote origin already exists` | `git remote set-url origin <URL>` |
| `Updates were rejected` | `git pull --rebase origin main` سپس push |
| `gh: command not found` | `sudo pacman -S github-cli` |
| Push کردن فایل‌های بزرگ | `git rm --cached <file>`، به `.gitignore` اضافه کنید |
| CI روی Ubuntu fail می‌شود | تست‌ها باید فقط از fake استفاده کنند؛ لاگ Actions را بفرستید |

## ۱۰. چک‌لیست نهایی

- [ ] تست‌ها پاس می‌شوند: `.venv/bin/python -m pytest`
- [ ] `git status` هیچ فایل شخصی/رمزی نشان نمی‌دهد
- [ ] README، INSTALL، ARCHITECTURE، SECURITY، CHANGELOG، LICENSE موجودند
- [ ] `.github/workflows/ci.yml` سبز است
- [ ] Release با ZIP ساخته شده
- [ ] Private vulnerability reporting فعال است
- [ ] اسکرین‌شات‌های واقعی در `docs/screenshots/` اضافه شده‌اند (اختیاری)

---

## English quick reference

```bash
# 0. prerequisites
sudo pacman -S --needed git github-cli
git config --global user.name "Your Name"
git config --global user.email "you@example.com"

# 1. verify nothing private is tracked
cd ~/local-network-control-center
git status --short
git check-ignore -v config/lncc.toml var/lncc.db

# 2. tests
.venv/bin/python -m pytest

# 3. commit (already staged by the preparation step)
git commit -m "Initial commit: Local Network Control Center 1.2.0"

# 4. authenticate and create the remote repository
gh auth login
gh repo create local-network-control-center --public --source=. --remote=origin --push

# 5. release
git tag -a v1.2.0 -m "LNCC 1.2.0"
git push origin v1.2.0
gh release create v1.2.0 dist/local-network-control-center-1.2.0.zip --title "LNCC 1.2.0" --notes-file CHANGELOG.md
```

Never commit `config/lncc.toml`, databases, logs, PSKs or backups. If a secret
was committed, rotate it first, then rewrite history with `git filter-repo`.
