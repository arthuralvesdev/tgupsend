# 🏛️ Architecture & Internal Design — `tgupsend`

This document details the internal design, component relationships, concurrency model, and execution workflows of **Telegram Media Uploader** (`tgupsend` v3.2).

---

## 1. High-Level Component Diagram

```mermaid
flowchart TD
    subgraph Filesystem ["Filesystem & Ingestion"]
        FS[Monitored Directory]
        WD[Watchdog Observer]
        IS[Initial Scan Thread]
    end

    subgraph Orchestration ["Orchestration & Queue"]
        EVH[FolderEventHandler]
        FT[FolderTracker]
        MU[MediaUploader]
    end

    subgraph Verification ["Integrity & State"]
        FRC[FileReadinessChecker]
        FFP[ffprobe Container Validation]
        DB[(sent_files.db SQLite WAL)]
    end

    subgraph Processing ["Processing & Optimization"]
        VC[VideoCompressor]
        GPU{GPU Encoder Available?}
        ENC_GPU[NVENC / AMF / QSV]
        ENC_CPU[CPU libx264 Fallback]
        THUMB[Thumbnail Generator]
    end

    subgraph Transport ["Transport & Delivery"]
        BOT[TelegramMTProtoBot]
        TL[Telethon Client]
        CRYPTG[cryptg Native C Acceleration]
        TG[(Telegram MTProto API)]
    end

    FS -->|Events| WD
    FS -->|Recursive Walk| IS
    WD --> EVH
    EVH -->|Notify| FT
    IS -->|Notify| FT

    FT -->|Folder Batches| MU
    MU -->|Check SHA-1| DB
    MU -->|Verify File Ready| FRC
    FRC --> FFP

    MU -->|Video >= 2000MB| VC
    VC --> GPU
    GPU -->|Yes| ENC_GPU
    GPU -->|No / Failed| ENC_CPU
    VC --> THUMB

    MU -->|Send Media| BOT
    BOT --> TL
    TL -.->|AES-IGE| CRYPTG
    TL -->|Parallel Workers| TG

    MU -->|Success| DB
```

---

## 2. Core Components Reference

### 2.1 `FolderTracker` and `FolderEventHandler`
- **Role:** Handles filesystem notifications emitted by Python's `watchdog` library.
- **Debounce Strategy:** Stores incoming events in an internal dictionary (`_pending[folder] = timestamp`).
- **Timing Parameters:**
  - `folder_idle_seconds`: Enforces an idle period after the last modification event before declaring a folder ready for processing.
  - `file_stable_seconds`: Ensures files inside the folder have stopped changing before dispatching.

### 2.2 `FileReadinessChecker`
- **Role:** Prevents the upload of partial, corrupted, or actively writing files (e.g. active downloads, rendering exports, network transfers).
- **Three-Tier Verification:**
  1. **Size Invariance:** Measures file size over multiple checks (`file_stable_checks`) across time intervals.
  2. **Timestamp Freshness:** Confirms that `time.time() - mtime >= stable_secs`.
  3. **Container Integrity:** For supported video formats (`.mp4`, `.mov`, `.mkv`, etc.), executes `ffprobe -select_streams v:0 -show_entries stream=codec_name -of json`. If the video atom (`moov`) is missing or unclosed, `ffprobe` returns non-zero, prompting the checker to wait (up to `max_wait_minutes=120`).

### 2.3 `VideoCompressor`
- **Role:** Handles dynamic compression and thumbnail generation for oversized media ($\ge$ `max_file_size_mb`).
- **Dynamic Bitrate Allocation:**
  $$\text{target\_bits} = \text{target\_mb} \times 8 \times 1024^2$$
  $$\text{video\_kbps} = \max\left(400, \frac{\frac{\text{target\_bits}}{\text{duration}} - 128{,}000}{1000}\right)$$
- **Hardware Acceleration:**
  - NVIDIA NVENC: `h264_nvenc` (preset `p4`, `-rc vbr`)
  - AMD AMF: `h264_amf` (quality `speed`)
  - Intel QuickSync: `h264_qsv` (preset `veryfast`)
  - CPU Fallback: `libx264` (preset `veryfast`)
- **Two-Pass Safeguard:** If the output still exceeds `target_size_mb`, an aggressive second pass downscales video to 720p (`scale=1280:-2`) with 96 kbps AAC audio.
- **Faststart Streaming:** Always appends `-movflags +faststart` to move metadata to the beginning of the container, enabling immediate playback on Telegram clients without downloading the full video first.

### 2.4 `TelegramMTProtoBot`
- **Role:** Communicates directly with Telegram's MTProto servers using `telethon.sync.TelegramClient`.
- **Parallel Upload Workers:** Supports chunked multi-connection uploads through `workers=upload_workers` (default `4`).
- **Native Acceleration:** Detects `cryptg`. When present, Telegram payload encryption/decryption bypasses pure Python and runs in compiled C.
- **Throttled Progress Reporting:** Tracks transferred bytes and logs progress only every 10% or every 60 seconds, displaying a progress bar, elapsed/total MB, and current speed in MB/s.

### 2.5 `SentFilesDB`
- **Role:** Persistent SQLite store keeping track of all sent media.
- **Schema:**
  ```sql
  CREATE TABLE sent_files (
      file_hash TEXT PRIMARY KEY,
      file_path TEXT,
      sent_at   TEXT DEFAULT (datetime('now','localtime'))
  );
  ```
- **Key Generation:** SHA-1 hash of the normalized absolute path (`hashlib.sha1(os.path.abspath(path).encode()).hexdigest()`).
- **Concurrency:** Uses `PRAGMA journal_mode=WAL` with a 10-second SQLite connection timeout and thread lock synchronization.

---

## 3. Upload Lifecycle Sequence

```mermaid
sequenceDiagram
    autonumber
    actor User as File System
    participant WT as Watchdog / InitialScan
    participant FT as FolderTracker
    participant MU as MediaUploader
    participant DB as SentFilesDB
    participant FRC as FileReadinessChecker
    participant VC as VideoCompressor
    participant TG as Telegram MTProto

    User->>WT: Media file created / modified
    WT->>FT: notify(path)
    loop Periodic Tick
        FT->>FT: Check folder_idle_seconds & file stability
    end
    FT->>MU: upload_folder(folder_path)
    MU->>DB: Filter files already in DB
    MU->>TG: send_message("📁 Uploading: <folder> | 📊 N file(s)")
    
    loop Each Pending File
        MU->>FRC: wait_until_ready(file)
        FRC-->>MU: Verified ready (ffprobe OK, size stable)
        
        alt Video >= max_file_size_mb
            MU->>VC: compress(video, target_mb)
            VC-->>MU: compressed_video.mp4 + thumbnail.jpg
        end
        
        MU->>TG: send_file(with progress callback)
        TG-->>MU: Upload completed
        MU->>DB: mark_sent(file_hash, file_path)
    end
    
    MU->>TG: send_message("✅ Completed: <folder>")
```

---

## 4. Concurrency Model

1. **Main Loop:** Runs `FolderTracker.tick()` once every second, triggering pending folders and supervising the `Observer` thread health.
2. **Initial Scan Thread:** Dispatched as a background daemon thread on boot to scan large directory trees without stalling the main execution or delaying real-time event watchers.
3. **Watchdog Observer Thread:** Spawns native OS filesystem listeners (`inotify` on Linux, `ReadDirectoryChangesW` on Windows, `FSEvents` on macOS).
4. **Telethon Worker Pool:** Telethon uses internal asyncio event loops and concurrent worker tasks to stream chunks over multiple parallel TCP connections.

---

## 5. Fault Tolerance & Error Recovery

| Failure Mode | Detection | Automated Recovery Action |
|---|---|---|
| Incomplete / downloading video | `ffprobe` non-zero exit code / missing `moov` | `FileReadinessChecker` sleeps and retries up to 120 minutes. |
| Telegram rate limit | `telethon.errors.FloodWaitError` | Sleeps for `e.seconds + 5` and retries automatically. |
| Transient network / RPC failure | `telethon.errors.RPCError` / generic exception | Up to 3 retry attempts with exponential delays (`15s`, `30s`). |
| GPU encoder crash / unsupported | FFmpeg process non-zero exit | Logs warning and automatically falls back to CPU `libx264`. |
| Process killed / rebooted | SIGTERM / Power off | SQLite WAL ensures no corrupted DB state. Resumes from unsent files upon restart. |
