<p align="center">
  <img src="assets/lncc.svg" width="110" alt="LNCC logo">
</p>

<h1 align="center">Local Network Control Center (LNCC)</h1>

<p align="center">
  <a href="https://github.com/sad44ra-code/local-network-control-center/actions/workflows/ci.yml"><img src="https://github.com/sad44ra-code/local-network-control-center/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/sad44ra-code/local-network-control-center/releases"><img src="https://img.shields.io/github/v/release/sad44ra-code/local-network-control-center?style=flat-square" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/sad44ra-code/local-network-control-center?style=flat-square" alt="License"></a>
  <img src="https://img.shields.io/badge/platform-Arch%20Linux-1793d1?style=flat-square" alt="Arch Linux">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square" alt="Python 3.11+">
</p>

<p align="center"><b>A local-first home network dashboard for Arch Linux + KDE Plasma.</b></p>
<p align="center">When Filtering Bypass Mode is active the project is also branded <b>IranHotspotGuard</b>.</p>

No cloud account. No telemetry. No packet interception. Everything is measured
from the machine you run it on.

---

## Screenshots

Real captures from the dashboard running on this machine.

| Dashboard | Devices |
|---|---|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Devices](docs/screenshots/devices.png) |

| Hotspot | Bypass Mode |
|---|---|
| ![Hotspot](docs/screenshots/hotspot.png) | ![Bypass Mode](docs/screenshots/bypass.png) |

| Security | Settings |
|---|---|
| ![Security](docs/screenshots/security.png) | ![Settings](docs/screenshots/settings.png) |

---

## English

### What it is

LNCC is a local web dashboard that manages and observes a home network:

- **Real system data** – interfaces, upstream connection, live speeds, totals,
  latency, uptime, wireless signal/channel (when hardware exposes them).
- **Device inventory** – discovered from the kernel neighbor table, DHCP leases
  and Wi-Fi station dumps; vendor names from the system IEEE OUI database.
- **Access control** – block/unblock, trusted/unknown tags, allowlist mode,
  renaming, notes, search and history. Enforcement uses a dedicated nftables
  table (and Docker's `DOCKER-USER` extension point when present).
- **Bandwidth accounting** – minute aggregates in SQLite, daily/weekly/monthly
  charts, top consumers and configurable alert thresholds. Interface and
  per-device counters only; payloads are never captured.
- **Security center** – new devices, blocked attempts, traffic spikes, heavy
  uploads, quota violations, internet loss and network configuration changes.
- **Wi-Fi hotspot** – hostapd + dnsmasq + nftables, WPA2/WPA3, SSID/password
  management, cryptographically secure password generation, QR code, client
  list, persistence and post-crash reconciliation.
- **Filtering Bypass Mode** – drives a Hiddify CLI instance, updates the
  subscription, tests candidates, selects the fastest working config, routes
  hotspot traffic through the tunnel, and restores normal routing on stop.
- **Desktop integration** – KDE launcher that starts the service on demand,
  prevents duplicate launchers, opens the browser and can stop/restart the
  service.
- **English + Persian UI** with full right-to-left layout in Persian.

### Honest hardware limitations

The project inspects hardware at runtime instead of assuming anything.
On **this** machine the latest inspection (2026-12-12) found:

| Component | Finding |
|---|---|
| Wi-Fi adapter | USB Realtek `0bda:8179`; with the installed `8188eu` DKMS driver it supports **AP mode** (mainline `rtl8xxxu` was client-only) |
| Upstream | Ethernet `enp3s0` when connected; USB Wi-Fi `wlp0s20u1` as fallback |
| Hotspot | **Working** via NetworkManager (WPA2-AES); single radio, so AP **or** client, never both |
| Old ADSL modem | TP-Link web UI at `192.168.1.1`; can be used as a manual bridge/AP |
| Existing VPN | Hiddify desktop app already running (port 17078), plus v2rayN/sing-box/xray |

Therefore this machine cannot verify everything end to end: the Wi-Fi adapter
supports AP mode only through an alternative DKMS driver, cannot run AP and
station at the same time, and Hiddify's desktop app already occupies its
default ports. The dashboard, device discovery, traffic measurement, alerting
and the NetworkManager hotspot are verified live. See
[`docs/SYSTEM-INSPECTION.md`](docs/SYSTEM-INSPECTION.md) and
[`docs/RTL8188EUS-AP-DRIVER.md`](docs/RTL8188EUS-AP-DRIVER.md).

To broadcast Wi-Fi you need an adapter that supports **AP (master) mode**. If
the upstream internet is also Wi-Fi, you need either a second adapter or an
adapter that supports **AP + station concurrently** – one adapter cannot
reliably receive internet and broadcast a hotspot at the same time. LNCC checks
this and refuses to start instead of pretending.

### Download

Prebuilt packages are on the [Releases](https://github.com/sad44ra-code/local-network-control-center/releases) page:

| Package | Use it for |
|---|---|
| [LNCC-1.2.0-x86_64.AppImage](https://github.com/sad44ra-code/local-network-control-center/releases/latest/download/LNCC-1.2.0-x86_64.AppImage) | Single-file installer and launcher: `chmod +x LNCC-1.2.0-x86_64.AppImage && ./LNCC-1.2.0-x86_64.AppImage` |
| [local-network-control-center-1.2.0.zip](https://github.com/sad44ra-code/local-network-control-center/releases/latest/download/local-network-control-center-1.2.0.zip) | Full source install: unzip, then run `./scripts/install.sh` |

A SHA-256 checksum is published next to each file on the release page.

### Platform support

LNCC talks directly to the Linux kernel (`/sys`, `/proc`, `iw`, nftables) and
systemd, so it runs on Linux only:

| Platform | Status | Notes |
|---|---|---|
| Arch Linux, Omarchy (KDE Plasma, Hyprland) | Full support | Primary target; AppImage and `install.sh` are tested here |
| Debian, Ubuntu, Fedora and other systemd distributions | Backend support | `install.sh` installs dependencies with `apt` or `dnf`; desktop menu entry may differ |
| Windows, macOS | Not supported | No `/sys`, `iw` or systemd; a native `.exe` could not monitor your network |

On a non-Arch distribution, run `./scripts/install.sh` as your desktop user and
review the steps it prints before confirming.

### Install (Arch Linux)

```bash
git clone https://github.com/sad44ra-code/local-network-control-center.git
cd local-network-control-center
./scripts/install.sh            # run as your desktop user; sudo is used for system steps
```

Then open **Local Network Control Center** from the KDE menu, or:

```bash
lncc-open                      # start service if needed + open browser
sudo lncc set-password         # recommended if you bind beyond loopback
```

The dashboard listens on `http://127.0.0.1:8787/` by default. See
[INSTALL.md](INSTALL.md) for manual installation, Hiddify setup, modem bridging,
rollback and uninstall.

**Omarchy / other Arch-based systems:** install the same way. Omarchy also uses
NetworkManager; use `nmtui`, `omarchy network` or the top-bar network panel
instead of the KDE applet. The `.desktop` launcher works under Hyprland too.

### Documentation

- [INSTALL.md](INSTALL.md) – installation, Hiddify on Arch, modem bridging, rollback
- [ARCHITECTURE.md](ARCHITECTURE.md) – components, data flow, privilege model
- [SECURITY.md](SECURITY.md) – threat model, hardening, limitations
- [CHANGELOG.md](CHANGELOG.md)
- [GITHUB-PUBLISHING.md](GITHUB-PUBLISHING.md) – how to publish this repository on GitHub (Persian + English)
- [docs/APPIMAGE.md](docs/APPIMAGE.md) – the AppImage installer/launcher
- [docs/SYSTEM-INSPECTION.md](docs/SYSTEM-INSPECTION.md) – this machine's real inspection

### Testing

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
```

86 tests cover configuration validation, password hashing, session/CSRF,
nftables script generation and injection rejection, counter parsing, hotspot
credential storage, Hiddify subscription parsing, device merging, the database,
rate computation, helper operations and the HTTP API.

### License

MIT.

---

<div dir="rtl" markdown="1">

## فارسی

### این پروژه چیست؟

**مرکز کنترل شبکه محلی (LNCC)** یک داشبورد وب محلی برای مدیریت و مشاهده شبکه خانه در Arch Linux و KDE Plasma است. وقتی «حالت عبور از فیلتر» فعال باشد، نام تجاری **IranHotspotGuard** نیز استفاده می‌شود.

بدون حساب ابری، بدون تله‌متری و بدون شنود بسته‌ها. همه اعداد از همان سیستمی که روی آن اجرا می‌شود اندازه‌گیری می‌شوند.

### امکانات

- **داده‌های واقعی سیستم:** رابط‌های شبکه، اتصال بالادست، سرعت زنده، مجموع مصرف، تأخیر، زمان فعالیت و اطلاعات وای‌فای در صورت وجود سخت‌افزار.
- **فهرست دستگاه‌ها:** از جدول همسایه‌های کرنل، اجاره‌های DHCP و اطلاعات ایستگاه‌های وای‌فای؛ نام سازنده از پایگاه OUI سیستم.
- **کنترل دسترسی:** مسدود/آزاد کردن، برچسب مورد اعتماد/ناشناس، حالت فقط لیست مجاز، تغییر نام، یادداشت، جستجو و تاریخچه. اعمال قوانین با یک جدول اختصاصی nftables (و در صورت وجود، زنجیره `DOCKER-USER` داکر).
- **حسابداری پهنای باند:** تجمیع دقیقه‌ای در SQLite، نمودار روزانه/هفتگی/ماهانه، پرمصرف‌ترین دستگاه‌ها و آستانه‌های هشدار قابل تنظیم. فقط شمارنده‌های رابط و دستگاه؛ محتوای بسته‌ها هرگز ذخیره نمی‌شود.
- **مرکز امنیت:** دستگاه جدید، تلاش‌های مسدودشده، جهش ترافیک، آپلود سنگین، عبور از سقف، قطع اینترنت و تغییر پیکربندی شبکه.
- **هات‌اسپات وای‌فای:** با hostapd و dnsmasq و nftables، پشتیبانی WPA2/WPA3، مدیریت SSID و رمز، ساخت رمز قوی تصادفی، کد QR، فهرست کاربران، ماندگاری تنظیمات و بازیابی خودکار.
- **حالت عبور از فیلتر:** کنترل Hiddify CLI، به‌روزرسانی اشتراک، آزمایش کانفیگ‌ها، انتخاب سریع‌ترین کانفیگ سالم، هدایت ترافیک هات‌اسپات از تونل و بازگرداندن مسیریابی عادی هنگام توقف.
- **یکپارچگی با KDE:** میانبر دسکتاپ برای اجرای سرویس در صورت نیاز، جلوگیری از اجرای تکراری، باز کردن مرورگر و توقف/راه‌اندازی دوباره.
- **رابط انگلیسی و فارسی** با چیدمان کامل راست‌به‌چپ.

### محدودیت واقعی سخت‌افزار

این پروژه هیچ فرضی درباره سخت‌افزار نمی‌کند و آن را در زمان اجرا بررسی می‌کند. روی **این** سیستم:

- آداپتور وای‌فای وجود ندارد (فقط اترنت `enp3s0`).
- مودم ADSL قدیمی TP-Link در `192.168.1.1` است و می‌تواند به‌صورت دستی در حالت Bridge/AP استفاده شود.
- اپلیکیشن Hiddify از قبل در حال اجراست و پورت ۱۷۰۷۸ را اشغال کرده است.

بنابراین قابلیت هات‌اسپات و مسیریابی کامل حالت عبور پیاده‌سازی و با تست واحد بررسی شده، اما روی این سخت‌افزار قابل آزمون نهایی نیست. داشبورد، شناسایی دستگاه‌ها، اندازه‌گیری ترافیک و هشدارها به‌صورت زنده آزمایش شده‌اند. جزئیات در `docs/SYSTEM-INSPECTION.md`.

برای پخش وای‌فای به آداپتوری نیاز است که حالت **AP** را پشتیبانی کند. اگر اینترنت بالادست هم وای‌فای باشد، به آداپتور دوم یا آداپتور با پشتیبانی هم‌زمان AP و کلاینت نیاز است؛ یک آداپتور نمی‌تواند هم‌زمان اینترنت بگیرد و هات‌اسپات پخش کند. LNCC این را بررسی می‌کند و در صورت نبود امکان، صادقانه از شروع خودداری می‌کند.

### نصب در Arch Linux

```bash
git clone https://github.com/sad44ra-code/local-network-control-center.git
cd local-network-control-center
./scripts/install.sh
```

سپس از منوی KDE گزینه **Local Network Control Center** را باز کنید یا:

```bash
lncc-open
sudo lncc set-password
```

داشبورد به‌طور پیش‌فرض روی `http://127.0.0.1:8787/` در دسترس است. راهنمای کامل در `INSTALL.md`.

**روی توزیع‌های دیگر لینوکس** (Debian/Ubuntu/Fedora): همین `install.sh` وابستگی‌ها را با `apt` یا `dnf` نصب می‌کند. ویندوز و مک پشتیبانی نمی‌شوند، چون LNCC مستقیم با هسته لینوکس و systemd کار می‌کند و یک فایل `.exe` واقعی نمی‌تواند شبکه شما را ببیند.

### حریم خصوصی و امنیت

- فقط از همین سیستم (یا شبکه مدیریتی که صریحاً مجاز شده) قابل دسترسی است.
- رمزها با scrypt ذخیره می‌شوند؛ کوکی نشست امضاشده و توکن CSRF اجباری است.
- برنامه وب با کاربر عادی اجرا می‌شود و تغییرات شبکه از طریق یک سرویس کمکی محدود با فهرست عملیات ثابت انجام می‌شود.
- هیچ شنود بسته، رمزگشایی HTTPS، اثر انگشت مرورگر یا ردیابی موقعیت مکانی وجود ندارد.
- مسدودسازی بر اساس MAC صددرصد قابل اتکا نیست، چون گوشی‌ها می‌توانند MAC تصادفی بسازند.

</div>
