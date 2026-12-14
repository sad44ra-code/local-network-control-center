# AppImage

`LNCC-<version>-x86_64.AppImage` is a **single-file installer + launcher**,
built from this repository.

## What it does

- If LNCC is already installed (`/usr/local/bin/lncc-open` exists), it simply
  opens the dashboard (starting the user service if needed).
- Otherwise it runs the normal installer once:
  - through a terminal if one is available (visible progress), or
  - through `pkexec` (polkit password dialog) when no terminal exists,
  - and then starts the dashboard and opens the browser.
- After the first run, installation is complete and the AppImage is just a
  convenient launcher.

## What it is not

It is **not** a fully portable GUI application. LNCC is a local web service
with a privileged helper and systemd units; those must be installed on the
system. The AppImage therefore needs administrator approval on first run and
is not sandboxed.

## Requirements

- Arch Linux or an Arch-based distribution (Omarchy included)
- `pkexec` (polkit) or a terminal emulator
- Internet for the Python dependencies (FastAPI, uvicorn, Jinja2, qrcode)

## Usage

```bash
chmod +x LNCC-1.2.0-x86_64.AppImage
./LNCC-1.2.0-x86_64.AppImage            # install if needed, then open dashboard
./LNCC-1.2.0-x86_64.AppImage --check    # environment detection only
./LNCC-1.2.0-x86_64.AppImage --version
```

Double-clicking it in KDE or Omarchy works too (the `--check` mode is useful
when debugging).

## Verify the download

```bash
sha256sum -c LNCC-1.2.0-x86_64.AppImage.sha256
```

## Build it yourself

```bash
# once: get appimagetool (see https://github.com/AppImage/appimagetool/releases)
sudo pacman -S --needed librsvg
APPIMAGETOOL=/path/to/appimagetool ./scripts/build-appimage.sh
```

Output: `dist/LNCC-<version>-x86_64.AppImage`.

The AppImage contains the project source under `usr/share/lncc/` (no personal
configuration, database, logs or secrets) plus a small `AppRun` launcher.
