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
  - [Telegram Notification Flow](#telegram-notification-flow)
  - [Ignored Folders Rule](#ignored-folders-rule)
- [Video Compression Engine & GPU Acceleration](#-video-compression-engine--gpu-acceleration)
- [File Integrity & Stability Checking](#-file-integrity--stability-checking)
- [Database & State History (`sent_files.db`)](#-database--state-history-sent_filesdb)
- [Logging & Progress Reporting](#-logging--progress-reporting)
- [Troubleshooting & FAQ](#-troubleshooting--faq)
- [System Architecture](#-system-architecture)

---

## 🔎 Overview

**Telegram Media Uploader** (`tgupsend`) is designed for continuous, unattended automation of local media libraries. Rather than relying on the standard HTTP Bot API (which imposes strict file size limits of 50 MB and slow single-thread uploads), the project connects via **native MTProto** using the **Telethon** library. This delivers:

- Media uploads up to **2 GB** (Telegram's official bot limit on MTProto).
- Multi-connection parallel chunk streaming (`upload_workers`).
- Automatic two-stage video compression for files exceeding 2 GB with GPU acceleration (NVENC, AMF, QuickSync) or CPU fallback.
- Multi-folder real-time monitoring and recursive subfolder scanning.
- Transactional SQLite state tracking that seamlessly resumes across reboots, network interruptions, or crashes.
- Modern desktop GUI built with PySide6 (Qt) featuring system tray integration, autostart on boot, and a full Windows installer wizard.

---

## ⚡ Key Features

- 🚀 **Native MTProto Protocol (Telethon):** Fast uploads utilizing parallel connection workers (`upload_workers=4`) and C-accelerated encryption via `cryptg`.
- 🖥️ **Modern Desktop GUI (PySide6):** Real-time telemetry, upload speed (MB/s), visual progress bar, colorized live logs, and searchable upload history.
- 🛎️ **System Tray & Desktop Notifications:** Minimizes cleanly to tray while continuing background monitoring; native desktop alerts on upload completion or failure.
- 📂 **Multi-Folder Monitoring (`watch_folders`):** Monitor multiple distinct directories simultaneously in a single process.
- 👁️ **Real-Time Directory Monitoring:** Instant notification on file creation, modification, or move events using `watchdog`.
- 🔍 **Recursive Background Initial Scan:** Recursively walks watch directories and nested subfolders upon startup, queuing pending files without blocking the UI or event listeners.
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
    "upload_workers": 4,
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
| `max_file_size_mb` | `float` | `2000` | Size threshold in MB. Videos at or above this limit trigger compression. |
| `target_size_mb` | `float` | `1900` | Target size in MB used for calculating compression bitrate. |
| `encoder` | `string` | `"auto"` | Video encoder selector: `"auto"`, `"nvenc"`, `"amf"`, `"qsv"`, or `"cpu"`. |
| `db_file` | `string` | `"sent_files.db"` | Path to SQLite database file tracking uploaded files. |
| `folder_idle_seconds` | `float` | `0` | Quiet period (in seconds) required for a folder before dispatching uploads. |
| `file_stable_seconds` | `float` | `10` | Minimum file age without modification before considering it ready. |
| `file_stable_checks` | `int` | `3` | Number of consecutive readings verifying file size invariance. |
| `delay_between_uploads` | `float` | `1` | Delay in seconds between successive uploads to prevent rate limiting. |
| `upload_workers` | `int` | `4` | Number of parallel chunk upload workers for Telethon MTProto client. |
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

### Telegram Notification Flow

When processing `Vacation_2026`:

1. **Folder Announcement:**
   ```
   📁 Uploading: Vacation_2026
   📊 2 file(s)
   ```
2. **Uploaded Files:**
   - `beach.jpg` (sent as high-resolution photo).
   - `drone_4k.mp4` (sent as streaming video with embedded thumbnail and duration attributes).
3. **Folder Completion:**
   ```
   ✅ Completed: Vacation_2026
   ```

### Ignored Folders Rule

By default, any folder whose name matches an entry in `ignored_folders` (case-insensitive, e.g., `Screens`, `temp`, `.git`), along with all nested contents, is **completely ignored** during startup scans and real-time monitoring.

---

## 🎬 Video Compression Engine & GPU Acceleration

When a video file meets or exceeds `max_file_size_mb` (2000 MB):

1. **Duration & Bitrate Calculation:**
   The engine executes `ffprobe` to determine precise duration. Bitrate is calculated via:
   $$\text{bitrate (kbps)} = \max\left(400, \frac{\text{target\_bits} - \text{audio\_bits}}{\text{duration}}\right)$$
   guaranteeing the output remains near `target_size_mb` (1900 MB).

2. **Encoder Selection:**
   - `"auto"` checks availability in order:
     1. **NVIDIA NVENC** (`h264_nvenc` with preset `p4`)
     2. **AMD AMF** (`h264_amf` with quality `speed`)
     3. **Intel QuickSync** (`h264_qsv` with preset `veryfast`)
     4. CPU Fallback (`libx264` with preset `veryfast`)
   - If GPU transcoding fails mid-process, the engine automatically retries with CPU encoding.

3. **Second-Stage Aggressive Downscale:**
   If the output file remains above `target_size_mb` after the first pass, a second pass is executed downscaling to **720p** (`scale=1280:-2`) with 96 kbps audio.

4. **Automatic Cleanup:**
   Temporary transcode files generated in `temp_compressed/` are safely deleted immediately following successful upload.

---

## 🛡️ File Integrity & Stability Checking

To prevent uploading partially-written files (from active downloads, network transfers, or video rendering), `FileReadinessChecker` conducts three validations:

1. **Size Invariance:** Performs consecutive readings (`file_stable_checks`) separated by fractional delays to ensure size is stationary.
2. **Modification Timestamp (`mtime`):** Verifies file has not been modified within `file_stable_seconds`.
3. **Container Integrity (`ffprobe`):** For video files, `ffprobe` validates the stream and verifies the MP4 `moov` atom is present before initiating transfer.

---

## 🗄️ Database & State History (`sent_files.db`)

Uploaded files are tracked in a local SQLite database:

```sql
CREATE TABLE sent_files (
    file_hash TEXT PRIMARY KEY,
    file_path TEXT,
    sent_at   TEXT DEFAULT (datetime('now','localtime'))
);
```

- `file_hash` is computed as the SHA-1 digest of the normalized absolute path:
  ```python
  hashlib.sha1(os.path.abspath(path).encode()).hexdigest()
  ```
- Upload history persists across reboots. You can inspect or clear records using `sqlite3`:

```bash
# Query uploaded count:
sqlite3 sent_files.db "SELECT count(*) FROM sent_files;"

# Inspect last 10 uploads:
sqlite3 sent_files.db "SELECT file_path, sent_at FROM sent_files ORDER BY sent_at DESC LIMIT 10;"

# Reset upload database:
sqlite3 sent_files.db "DELETE FROM sent_files;"
```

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
