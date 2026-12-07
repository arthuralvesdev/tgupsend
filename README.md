# 📡 Telegram Media Uploader (`tgupsend`)

Automated local directory monitoring with high-performance media uploading (photos & videos) to Telegram channels and groups, powered by native MTProto via **Telethon**, hardware-accelerated video compression (**FFmpeg / GPU**), and transactional SQLite state tracking.

---

<p align="center">
  🌐 <b>Languages / Idiomas:</b>
  <b>English</b> |
  <a href="README.pt.md">Português</a> |
  <a href="README.es.md">Español</a>
</p>

---

## 📑 Table of Contents

- [Overview](#-overview)
- [Key Features](#-key-features)
- [Prerequisites](#-prerequisites)
- [Installation](#-installation)
- [Obtaining Telegram Credentials](#-obtaining-telegram-credentials)
- [Configuration (`config.json`)](#-configuration-configjson)
  - [Example Configuration](#example-configjson)
  - [Parameter Reference](#parameter-reference)
- [How to Run](#-how-to-run)
  - [1. Native Desktop GUI](#1-native-desktop-gui)
  - [2. Command-Line Interface (CLI)](#2-command-line-interface-cli)
  - [3. Windows Standalone Executable & Setup Wizard](#3-windows-standalone-executable--setup-wizard-exe--installer)
  - [4. Running as a Linux Systemd Service](#4-running-as-a-linux-systemd-service)
- [Folder Structure and Behavior](#-folder-structure-and-behavior)
  - [Directory Tree Example](#directory-tree-example)
  - [Folder status](#folder-status)
  - [Ignored Folders Rule](#ignored-folders-rule)
- [Compression, integrity and storage](#compression-integrity-and-storage)
- [Logging & Progress Reporting](#-logging--progress-reporting)
- [Troubleshooting & FAQ](#-troubleshooting--faq)
- [System Architecture](#-system-architecture)

---

## 🔎 Overview

**Telegram Media Uploader** (`tgupsend`) is designed for continuous, unattended automation of local media libraries. Rather than relying on the standard HTTP Bot API (which imposes strict file size limits of 50 MB and slow single-thread uploads), the project connects via **native MTProto** using the **Telethon** library. This delivers:

- Uploads up to a conservative MTProto bot cap of **2,000 MiB**, with serial file blocks and `cryptg` acceleration.
- Adaptive video compression and optional independently playable parts; GPU encoding with CPU fallback.
- Multi-folder real-time monitoring and recursive subfolder scanning.
- Transactional SQLite state tracking that seamlessly resumes across reboots, network interruptions, or crashes.
- Modern desktop GUI built with PySide6 (Qt) featuring system tray integration, autostart on boot, and a full Windows installer wizard.

---

## ⚡ Key Features

- **Native MTProto (Telethon):** `cryptg` accelerates encryption without adding upload connections.
- 🖥️ **Modern Desktop GUI (PySide6):** Real-time telemetry, upload speed (MB/s), visual progress bar, colorized live logs, and searchable upload history.
- 🛎️ **System Tray & Desktop Notifications:** Minimizes cleanly to tray while continuing background monitoring; native desktop alerts on upload completion or failure.
- 📂 **Multi-Folder Monitoring (`watch_folders`):** Monitor multiple distinct directories simultaneously in a single process.
- 👁️ **Real-Time Directory Monitoring:** Instant notification on file creation, modification, or move events using `watchdog`.
- 🔍 **Recursive Background Initial Scan:** Recursively walks watch directories and nested subfolders upon startup, queuing pending files without blocking the UI or event listeners.
- 🎬 **Smart Video Compression:**
  - Compresses videos above the effective upload cap. The target config guides bitrate; the actual bytes determine acceptance.
  - Hardware GPU acceleration: **NVIDIA NVENC** (`h264_nvenc`), **AMD AMF** (`h264_amf`), or **Intel QuickSync** (`h264_qsv`), with automatic fallback to CPU (`libx264`).
  - Recalculates from measured output, re-encoding the original within a bounded number of attempts.
  - Generates custom thumbnail image and embeds video stream attributes (width, height, duration, faststart streaming flag).
- **Readiness and integrity:** Debounced filesystem events, periodic reconciliation, source generation checks and strict media decoding.
- **Durable SQLite queue:** Destination-scoped jobs, SHA-256 content deduplication, retry deadlines and confirmed Telegram receipts.
- **Folder status:** Shown in the dashboard. A failed file cannot make its folder complete.
- 🚫 **Configurable Folder Exclusions (`ignored_folders`):**
  - Automatically skips configured folder names (e.g., `Screens`, `temp`, `.git`) and all nested subfolders.
- 📦 **Standalone Binaries & Windows Installer:**
  - Inno Setup 6 installer wizard for Windows with Start Menu shortcuts, Desktop icon, and uninstaller.
  - Standalone single-file executable requiring no pre-installed Python.

---

## 📋 Prerequisites

1. **Python 3.9+** installed.
2. **FFmpeg** and **ffprobe** installed and available in system `PATH`.
3. *(Optional)* C Compiler (recommended for building `cryptg`).

### Installing FFmpeg

- **Ubuntu / Debian:**
  ```bash
  sudo apt update && sudo apt install -y ffmpeg python3-pip
  ```

- **Arch Linux / Manjaro / CachyOS:**
  ```bash
  sudo pacman -S ffmpeg python
  ```

- **macOS (Homebrew):**
  ```bash
  brew install ffmpeg
  ```

- **Windows:**
  - Via `winget`:
    ```powershell
    winget install Gyan.FFmpeg
    ```
  - Or download official binaries from [ffmpeg.org](https://ffmpeg.org/download.html) and add the `bin` folder to system `PATH`.

---

## 🔧 Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/arthuralvesdev/tgupsend.git
   cd tgupsend
   ```

2. **Create and activate a virtual environment:**
   ```bash
   python -m venv .venv

   # On Linux/macOS:
   source .venv/bin/activate

   # On Windows (PowerShell):
   .\.venv\Scripts\Activate.ps1
   # On Windows (CMD):
   .\.venv\Scripts\activate.bat
   ```

3. **Install project dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. *(Optional, highly recommended)* **Install `cryptg` for C-accelerated encryption:**
   ```bash
   pip install cryptg
   ```

---

## 🔑 Obtaining Telegram Credentials

`tgupsend` connects a bot account through MTProto. Three credentials are required:

### 1. Bot Token
1. Open Telegram and search for [@BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow the instructions to set a name and username.
3. Save the generated token (e.g., `123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ`).

### 2. Telegram API ID and API Hash
1. Log in to [https://my.telegram.org](https://my.telegram.org) with your Telegram phone number.
2. Navigate to **API development tools**.
3. Create a new app (title and short name can be arbitrary, e.g. `tgupsend`).
4. Note your numeric **`api_id`** and hexadecimal string **`api_hash`**.

### 3. Destination Chat ID
- Add your bot as an **Administrator** in the target channel or group.
- To obtain the Chat ID:
  - Add [@userinfobot](https://t.me/userinfobot) or [@RawDataBot](https://t.me/RawDataBot) to the group, or:
  - Visit `https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates` and look for `"chat":{"id": -100xxxxxxxxxx}`.

---

## ⚙️ Configuration (`config.json`)

You can configure settings via the GUI **Settings** dialog or by editing `config.json`:

```bash
cp config.example.json config.json
```

### Example `config.json`

```json
{
    "bot_token": "123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ",
    "chat_id": "-1001234567890",
    "telegram_api_id": 12345678,
    "telegram_api_hash": "0123456789abcdef0123456789abcdef",
    "telegram_session_name": "telegram_uploader",
    "watch_folders": [
        "C:\\Media\\Folder1",
        "C:\\Media\\Folder2"
    ],
    "max_file_size_mb": 2000,
    "target_size_mb": 1900,
    "encoder": "auto",
    "db_file": "sent_files.db",
    "folder_idle_seconds": 0,
    "file_stable_seconds": 10,
    "file_stable_checks": 3,
    "delay_between_uploads": 1,
    "split_oversize": false,
    "enable_notifications": true,
    "ignored_folders": ["Screens", "temp", ".git"],
    "autostart_on_boot": false,
    "start_minimized": false
}
```

### Parameter Reference

| Parameter | Type | Default | Description |
|---|---|---|---|
| `bot_token` | `string` | *(required)* | Telegram Bot Token from `@BotFather`. |
| `chat_id` | `string` / `int` | *(required)* | Target channel, group, or user ID (e.g., `"-1001234567890"`). |
| `telegram_api_id` | `int` | *(required)* | Numeric API ID from `my.telegram.org`. |
| `telegram_api_hash` | `string` | *(required)* | Alphanumeric API Hash from `my.telegram.org`. |
| `telegram_session_name` | `string` | `"telegram_uploader"` | Base filename for the Telethon session storage (`.session`). |
| `watch_folder` / `watch_folders` | `string` / `array` | *(required)* | Single path or list of paths to directories being monitored. |
| `max_file_size_mb` | `float` | `2000` | Hard limit in MiB, clamped to the transport ceiling. Videos strictly above it are compressed. |
| `target_size_mb` | `float` | `1900` | Compression planning target in MiB. |
| `encoder` | `string` | `"auto"` | Video encoder selector: `"auto"`, `"nvenc"`, `"amf"`, `"qsv"`, or `"cpu"`. |
| `db_file` | `string` | `"sent_files.db"` | Path to SQLite database file tracking uploaded files. |
| `folder_idle_seconds` | `float` | `0` | Quiet period (in seconds) required for a folder before dispatching uploads. |
| `file_stable_seconds` | `float` | `10` | Minimum file age without modification before considering it ready. |
| `file_stable_checks` | `int` | `3` | Number of consecutive readings verifying file size invariance. |
| `delay_between_uploads` | `float` | `1` | Delay in seconds between successive uploads to prevent rate limiting. |
| `upload_order` | `string` | `"priority"` | Prefer the current folder without waiting for encoding, use strict order (`"folder"`), or dispatch across all ready folders (`"productive"`). Legacy `"random"` maps to `"productive"`. |
| `excluded_paths` | `array` | `[]` | Files or entire directory trees excluded by the library preview. Originals are not removed. |
| `split_oversize` | `bool` | `false` | Allow separate playable parts when one video cannot fit. |
| `enable_notifications` | `bool` | `true` | Enables native system desktop notifications via tray icon. |
| `ignored_folders` | `array` | `["Screens"]` | List of folder names automatically ignored during scanning. |
| `autostart_on_boot` | `bool` | `false` | Automatically launches the application on system user login. |
| `start_minimized` | `bool` | `false` | Starts the application minimized into the system tray. |

---

## ▶️ How to Run

### 1. Native Desktop GUI

To launch the cross-platform PySide6 graphical interface (Windows, macOS, Linux):

```bash
python gui_uploader.py
# or
python -m tgupsend
```

**GUI Features:**
- 📊 **Real-Time Telemetry:** Live upload speed (MB/s), visual progress bar, ETA, and active FFmpeg video transcoding details.
- ⚙️ **Settings Dialog:** Visual form to manage Telegram credentials, folder picker dialog, and instant connection test button.
- 🛎️ **System Tray Integration:** Minimizes cleanly to tray while continuing background monitoring; right-click menu to pause, resume, or restore.
- **Queue management:** Change modes while monitoring, prioritize or pause jobs and folders, and see why delivery is waiting. Strict order never skips the next file. The flexible modes use one of every eight ordinary selections for the oldest eligible work.
- **Library Preview and workflow ETA:** Review and exclude files before starting. Estimates use recent measurements and account for concurrent conversion and upload. When timing or delivery is uncertain, the dashboard does not show a completion time.
- 📜 **Activity History & Live Logs:** View historical uploads queried directly from SQLite, along with a live streaming colorized log console.

---

### 2. Command-Line Interface (CLI)

To run in headless or terminal mode:

```bash
python telegram_uploader.py
# or
python -m tgupsend --cli
```

Startup sequence:
1. Validates configuration and verifies mandatory fields.
2. Connects to MTProto servers and authenticates bot.
3. Loads SQLite history and displays recorded upload count.
4. Starts recursive background initial scan to identify and queue pending files.
5. Starts filesystem watcher (`watchdog`).
6. Graceful shutdown on `Ctrl+C`.

---

### 3. Windows Standalone Executable & Setup Wizard (`.exe` & Installer)

You can bundle `tgupsend` into a single standalone Windows executable or a full setup installer wizard with Start Menu shortcuts, Desktop icon, and uninstaller:

- **Via Automated Build Scripts:**
  ```cmd
  :: Command Prompt (CMD):
  build_windows.bat

  :: PowerShell:
  .\build_windows.ps1
  ```
  The standalone executable will be generated at `dist\tgupsend.exe`, and if Inno Setup is installed, the setup wizard installer will be compiled to `dist\tgupsend-setup-v3.3.0.exe`.

- **Via Inno Setup Directly (after PyInstaller build):**
  ```cmd
  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\tgupsend.iss
  ```

- **Via Linux Automated Build Script:**
  ```bash
  ./build_linux.sh
  ```
  The standalone Linux binary will be produced in `dist/tgupsend`.

- **Via GitHub Actions (Multi-Platform Cloud CI):**
  The repository includes `.github/workflows/build-binaries.yml`, which compiles `dist/tgupsend.exe` and `dist/tgupsend-setup-*.exe` (Windows), plus `dist/tgupsend` (Linux) automatically in cloud runners on release tags or via manual workflow trigger (*Actions* tab in GitHub).

---

### 4. Running as a Linux Systemd Service

For continuous 24/7 background operation:

1. Create `/etc/systemd/system/telegram-uploader.service`:

```ini
[Unit]
Description=Telegram Media Uploader (tgupsend)
After=network.target

[Service]
Type=simple
User=arthur
WorkingDirectory=/home/arthur/tgupsend
ExecStart=/home/arthur/tgupsend/.venv/bin/python /home/arthur/tgupsend/telegram_uploader.py
Restart=on-failure
RestartSec=10
StandardOutput=journal
StandardError=journal
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

> ⚠️ Replace `User`, `WorkingDirectory`, and the Python binary path with the appropriate values for your system.

2. Enable and start the service:
```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-uploader
sudo systemctl start telegram-uploader
```

---

## 📁 Folder Structure and Behavior

The uploader recursively monitors all directories specified in `watch_folders`. Files in the root and in any subfolders are grouped and uploaded systematically.

### Directory Tree Example

```
monitorar/
├── Vacation_2026/
│   ├── beach.jpg
│   ├── drone_4k.mp4
│   └── Screens/                <-- AUTOMATICALLY IGNORED
│       ├── screenshot_01.png
│       └── screenshot_02.png
├── Documents/
│   ├── receipt.png
│   └── lecture.mkv
└── standalone_photo.jpg
```

### Folder status

The dashboard distinguishes waiting, processing, retry, paused, partial, failed, and confirmed completion. Telegram receives media messages, not unconditional folder completion announcements.

### Ignored Folders Rule

By default, any folder whose name matches an entry in `ignored_folders` (case-insensitive, e.g., `Screens`, `temp`, `.git`), along with all nested contents, is **completely ignored** during startup scans and real-time monitoring.

---

## Compression, integrity and storage

See the [architecture guide](docs/architecture.md) for byte limits, adaptive encoding, validation, queue states, and reconciliation. Preserve the database and its `.tgupsend-parts` workspace when updating. Removing sent history does not reset durable receipts.

For Windows, follow the [backup and rollback procedure](README.pt.md#atualização-migração-e-reversão-no-windows).

---

## 📝 Logging & Progress Reporting

- **Console / stdout:** Clean, formatted output at `INFO` level.
- **Log File (`uploader.log`):** In-depth `DEBUG` entries with timestamps:
  ```
  [2026-10-11 14:32:01] INFO     Uploading video: drone_4k.mp4 (1450 MB)
  [2026-10-11 14:32:30] INFO     Upload drone_4k.mp4: [##########----------]  50.0% (725/1450 MB | 24.2 MB/s)
  [2026-10-11 14:33:02] INFO     Upload finished: drone_4k.mp4 [####################] 100.0% | avg 23.8 MB/s
  ```

---

## ❓ Troubleshooting & FAQ

### 1. `cryptg NOT installed. Run: pip install cryptg`
- **Cause:** C acceleration extension is not installed in the Python environment.
- **Solution:** Run `pip install cryptg`. If compilation fails due to a missing compiler, install `gcc` / `build-essential` on Linux or Visual Studio C++ Build Tools on Windows. The program continues to function without it, using pure-Python encryption with reduced upload throughput.

### 2. `FloodWaitError: waiting X seconds...`
- **Cause:** Telegram API rate limits triggered by excessive requests.
- **Behavior:** The uploader automatically sleeps for the requested interval (`e.seconds + 5`) and resumes without dropping jobs.

### 3. `Required field not configured: 'key' in config.json`
- **Cause:** A required parameter (`bot_token`, `chat_id`, `telegram_api_id`, `telegram_api_hash`, `watch_folders`) retains its default placeholder value or is empty.
- **Solution:** Enter valid credentials in `config.json` or configure them via the desktop Settings dialog.

### 4. `No MTProto connection`
- **Cause:** Authentication failure or invalid credentials.
- **Solution:**
  - Verify `bot_token` with `@BotFather`.
  - Verify numeric `telegram_api_id` and hexadecimal `telegram_api_hash` match `my.telegram.org`.
  - Confirm outbound network connectivity on ports 443 and 80.

### 5. Large files fail during compression
- **Cause:** FFmpeg missing from `PATH` or insufficient free disk space.
- **Solution:**
  - Verify `ffmpeg -version` in terminal.
  - Ensure enough free space exists for temporary transcode storage in `temp_compressed/`.

---

## 🏛️ System Architecture

For in-depth architectural details, event bus lifecycle, and component interaction diagrams:
👉 **[docs/architecture.md](docs/architecture.md)**

---

<p align="center">
  Engineered for speed, stability, and resilient media automation.
</p>
