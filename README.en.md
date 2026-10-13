# 📡 Telegram Media Uploader (`tgupsend`)

Automated local directory monitoring with high-performance media uploading (photos & videos) to Telegram channels and groups, powered by native MTProto via **Telethon**, hardware-accelerated video compression (**FFmpeg / GPU**), and transactional SQLite state tracking.

---

<p align="center">
  🌐 <b>Languages / Idiomas:</b>
  <a href="README.md">Português</a> |
  <a href="README.en.md">English</a>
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
  - [Direct Execution](#direct-execution)
  - [Running as a Linux Systemd Service](#running-as-a-linux-systemd-service)
- [Folder Structure and Behavior](#-folder-structure-and-behavior)
  - [Directory Tree Example](#directory-tree-example)
  - [Telegram Notification Flow](#telegram-notification-flow)
  - [Ignored Folders Rule (`Screens`)](#ignored-folders-rule-screens)
- [Video Compression Engine & GPU Acceleration](#-video-compression-engine--gpu-acceleration)
- [File Integrity & Stability Checking](#-file-integrity--stability-checking)
- [Database & State History (`sent_files.db`)](#-database--state-history-sent_filesdb)
- [Logging & Progress Reporting](#-logging--progress-reporting)
- [Troubleshooting & FAQ](#-troubleshooting--faq)
- [System Architecture](#-system-architecture)

---

## 🔎 Overview

**Telegram Media Uploader v3.2** (`tgupsend`) is designed for continuous, unattended automation of local media libraries. Rather than relying on the standard HTTP Bot API (which imposes strict file size limits and slow single-thread uploads), the project connects via **native MTProto** using the **Telethon** library. This delivers:

- Media uploads up to **2 GB** (Telegram's official bot limit on MTProto).
- Multi-connection parallel chunk streaming (`upload_workers`).
- Automatic two-stage video compression for files exceeding 2 GB.
- SQLite state tracking that seamlessly resumes across reboots, network interruptions, or crashes.

---

## ⚡ Key Features

- 🚀 **Native MTProto Protocol (Telethon):** Fast uploads utilizing parallel connection workers (`upload_workers=4`) and C-accelerated encryption via `cryptg`.
- 👁️ **Real-Time Directory Monitoring:** Instant notification on file creation, modification, or move events using `watchdog`.
- 🔍 **Background Initial Scan:** Recursively walks the watch directory upon startup in a separate background thread, queuing pending files without blocking event listeners.
- 🎬 **Smart Video Compression:**
  - Automatically triggers when video file size $\ge$ `max_file_size_mb` (2000 MB).
  - Dynamically calculates target video bitrate from exact duration to hit `target_size_mb` (1900 MB).
  - Hardware GPU acceleration: **NVIDIA NVENC** (`h264_nvenc`), **AMD AMF** (`h264_amf`), or **Intel QuickSync** (`h264_qsv`), with automatic fallback to CPU (`libx264`).
  - Second-stage aggressive downscaling (720p) if the first pass remains above the size ceiling.
  - Generates custom thumbnail image and embeds video stream attributes (width, height, duration, faststart streaming flag).
- 🛡️ **File Readiness & Anti-Corruption (`FileReadinessChecker`):**
  - Multi-reading size stability verification (`file_stable_checks`).
  - Inactivity window check (`file_stable_seconds`).
  - Container inspection via `ffprobe` to ensure the file is complete and not actively downloading or missing the MP4 `moov` atom.
- 🗃️ **Reliable SQLite Tracking:**
  - Thread-safe SQLite database (`sent_files.db`) with Write-Ahead Logging (`WAL`).
  - Indexed primary key using SHA-1 hash of the normalized absolute path.
- 📁 **Subfolder Organization & Grouping:**
  - Dispatches folder announcement messages (`📁 Uploading: <name> | 📊 N file(s)`).
  - Uploads files sequentially with anti-flood delay (`delay_between_uploads`).
  - Sends folder completion messages (`✅ Completed: <name>`).
- 🚫 **Automatic Folder Ignore Rule:**
  - Automatically skips any directory named `Screens` (case-insensitive) and all nested files.
- 📊 **Clean, Throttled Progress Bar:**
  - Real-time percentage, MB/s throughput, and visual progress bar logged every 10% or every 60 seconds to eliminate log spam.
- 🔄 **Resilience & Fault Tolerance:**
  - Automatically respects Telegram `FloodWaitError` with backoff sleeps.
  - Up to 3 retry attempts with exponential delays for network or RPC errors.

---

## 📋 Prerequisites

1. **Python 3.9+** installed.
2. **FFmpeg** and **ffprobe** installed and available in system `PATH`.
3. C Compiler (optional, recommended for compiling `cryptg`).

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
  - Download official binaries from [ffmpeg.org](https://ffmpeg.org/download.html) or via `winget`:
    ```powershell
    winget install Gyan.FFmpeg
    ```
  - Ensure `ffmpeg` and `ffprobe` are added to system environment variables (`PATH`).

---

## 🔧 Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/arthuralvesdev/tgupsend.git
   cd tgupsend
   ```

2. **Create and activate a virtual environment:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   # On Windows:
   # .venv\Scripts\activate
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
2. Send `/newbot` and follow the instructions.
3. Save the token (e.g. `123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ`).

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

Generate your config file from the provided example:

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
    "watch_folder": "/path/to/media/folder",
    "max_file_size_mb": 2000,
    "target_size_mb": 1900,
    "encoder": "auto",
    "db_file": "sent_files.db",
    "folder_idle_seconds": 0,
    "file_stable_seconds": 10,
    "file_stable_checks": 3,
    "delay_between_uploads": 1,
    "upload_workers": 4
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
| `watch_folder` | `string` | *(required)* | Absolute or relative path to the directory being monitored. |
| `max_file_size_mb` | `float` | `2000` | Size threshold in MB. Videos at or above this limit trigger compression. |
| `target_size_mb` | `float` | `1900` | Target size in MB used for calculating compression bitrate. |
| `encoder` | `string` | `"auto"` | Video encoder selector: `"auto"`, `"nvenc"`, `"amf"`, `"qsv"`, or `"cpu"`. |
| `db_file` | `string` | `"sent_files.db"` | Path to SQLite database file tracking uploaded files. |
| `folder_idle_seconds` | `float` | `0` | Quiet period (in seconds) required for a folder before dispatching uploads. |
| `file_stable_seconds` | `float` | `10` | Minimum file age without modification before considering it ready. |
| `file_stable_checks` | `int` | `3` | Number of consecutive readings verifying file size invariance. |
| `delay_between_uploads` | `float` | `1` | Delay in seconds between successive uploads to prevent rate limiting. |
| `upload_workers` | `int` | `4` | Number of parallel chunk upload workers for Telethon MTProto client. |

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
4. Starts initial background scan to process any existing unuploaded media.
5. Starts filesystem watcher (`watchdog`).
6. Graceful shutdown on `Ctrl+C`.
---
### 3. Standalone Windows Executable (`.exe`)

You can bundle `tgupsend` into a single standalone Windows executable with no Python installation required for end-users:

- **Via Automated Build Scripts:**
  ```cmd
  :: Command Prompt (CMD):
  build_windows.bat

  :: PowerShell:
  .\build_windows.ps1
  ```
  The single-file executable will be produced in `dist\tgupsend.exe`.

- **Via PyInstaller Directly:**
  ```cmd
  pip install pyinstaller
  pyinstaller --clean tgupsend.spec
  ```

- **Via Linux Automated Build Script:**
  ```bash
  ./build_linux.sh
  ```
  The standalone Linux binary will be produced in `dist/tgupsend`.

- **Via GitHub Actions (Multi-Platform Cloud CI):**
  The repository includes `.github/workflows/build-binaries.yml`, which compiles both `tgupsend.exe` (Windows) and `tgupsend` (Linux) automatically in cloud runners on release tags or via manual workflow trigger (*Actions* tab in GitHub).
---

### Running as a Linux Systemd Service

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

2. Reload and enable service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-uploader
sudo systemctl start telegram-uploader
```

3. Follow live output:

```bash
journalctl -u telegram-uploader -f
```

---

## 📁 Folder Structure and Behavior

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
│   └── tutorial.mkv
└── root_photo.jpg
```

### Telegram Notification Flow

When processing `Vacation_2026`:

1. **Header Announcement:**
   ```
   📁 Uploading: Vacation_2026
   📊 2 file(s)
   ```
2. **Media Dispatch:**
   - `beach.jpg` (uploaded as high-resolution photo).
   - `drone_4k.mp4` (uploaded with streaming flag, embedded video attributes, and thumbnail).
3. **Completion Message:**
   ```
   ✅ Completed: Vacation_2026
   ```

### Ignored Folders Rule (`Screens`)

Any folder named `Screens` (case-insensitive), along with any files or directories inside it, is skipped during both startup scans and real-time events.

---

## 🎬 Video Compression Engine & GPU Acceleration

When an incoming video is $\ge$ `max_file_size_mb` (2000 MB):

1. **Bitrate Calculation:**
   Duration is extracted via `ffprobe`. Target bitrate is calculated as:
   $$\text{bitrate (kbps)} = \max\left(400, \frac{\text{target\_bits} - \text{audio\_bits}}{\text{duration}}\right)$$
2. **Encoder Selection:**
   - `"auto"` checks GPU availability in order: **NVIDIA NVENC** $\rightarrow$ **AMD AMF** $\rightarrow$ **Intel QuickSync** $\rightarrow$ **CPU (`libx264`)**.
   - If a GPU run fails, it automatically retries with CPU encoding.
3. **Aggressive Fallback (Stage 2):**
   If the compressed output is still $\ge$ `target_size_mb`, a secondary pass scales resolution to **720p** (`scale=1280:-2`) and lowers audio to 96 kbps.
4. **Cleanup:**
   Temporary files created in `temp_compressed/` are automatically deleted upon upload completion.

---

## 🛡️ File Integrity & Stability Checking

`FileReadinessChecker` performs three sequential checks:

1. **Size Invariance:** Probes file size over `file_stable_checks` intervals to ensure write completion.
2. **mtime Threshold:** Verifies the modification timestamp is older than `file_stable_seconds`.
3. **Container Validity:** Verifies video container via `ffprobe` to ensure the MP4 `moov` atom is present and the file is not incomplete.

---

## 🗄️ Database & State History (`sent_files.db`)

Uploaded files are indexed in SQLite:

```sql
CREATE TABLE sent_files (
    file_hash TEXT PRIMARY KEY,
    file_path TEXT,
    sent_at   TEXT DEFAULT (datetime('now','localtime'))
);
```

### Inspection & Management

```bash
# Query uploaded count:
sqlite3 sent_files.db "SELECT count(*) FROM sent_files;"

# Inspect recent uploads:
sqlite3 sent_files.db "SELECT file_path, sent_at FROM sent_files ORDER BY sent_at DESC LIMIT 10;"

# Clear history to force re-uploading:
sqlite3 sent_files.db "DELETE FROM sent_files;"
```

---

## 📝 Logging & Progress Reporting

- **Stdout:** Informative, high-level logs at `INFO` level.
- **Log File (`uploader.log`):** Detailed records at `DEBUG` level:
  ```
  [2026-10-11 14:32:01] INFO     Uploading video: drone_4k.mp4 (1450 MB)
  [2026-10-11 14:32:30] INFO     Upload drone_4k.mp4: [##########----------]  50.0% (725/1450 MB | 24.2 MB/s)
  [2026-10-11 14:33:02] INFO     Upload finished: drone_4k.mp4 [####################] 100.0% | avg 23.8 MB/s
  ```

---

## ❓ Troubleshooting & FAQ

### 1. `cryptg NOT installed`
Run `pip install cryptg`. Requires a C compiler. The uploader still functions without it, but native encryption acceleration will be disabled.

### 2. `FloodWaitError`
Telegram rate limit hit. The uploader automatically sleeps for the requested duration (`e.seconds + 5`) and resumes automatically.

### 3. `No MTProto connection`
Verify `bot_token`, `telegram_api_id`, and `telegram_api_hash`. Ensure outbound connectivity to Telegram MTProto ports (443 and 80).

---

## 🏛️ System Architecture

For internal component diagrams, data flows, and concurrency models, see:
👉 **[docs/architecture.md](docs/architecture.md)**
