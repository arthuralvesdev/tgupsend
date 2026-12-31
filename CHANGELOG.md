# Changelog

## 3.10.1

- In **Sequential by folder** (`upload_order = "folder"`) mode, enforce strict folder isolation across both delivery and FFmpeg encoding so neither uploader nor encoder touches another folder before the active folder finishes completely.
- Within the active folder in **Sequential by folder** mode, always send direct (non-compression) files first in deterministic order and leave files requiring compression (pending, encoding, or already compressed) for last inside that same folder, while still encoding videos of the active folder in parallel.

## 3.10.0

- Redesign the desktop interface in an **iOS Craft / Apple HIG** visual system across **Light**, **Dark**, and absolute-black **Dark OLED** (`#000000`), replacing heavy borders with tonal surface elevation, hairline dividers, pill controls, squircle icon badges, and iOS Inset Grouped settings.
- Introduce an **Apple Sidebar (iPadOS / macOS Split View)** layout grouping Operation (`Queue`, `Folders`, `Error Center`) and Activity (`Sent History`, `Live Logs`, `Health`) with dynamic count badges, contextual page headers, and Live Activity upload/compression cards focused on the Queue workspace.
- Add animated **Recheck folders** feedback (continuous vector refresh rotation with concurrent-click protection and clean reset across all exit paths) plus an inline Folders discovery banner clearly reporting newly found folders (highlighted with a `New` / `Nova` pill badge) or confirming when no new folders were found, in both stopped and live modes (`pt_BR` and `en`).
- Add motion primitives (`ProgressAnimator`, `RotatingIconController`, `fade_in_widget`) and a custom animated `IOSToggleSwitch` respecting system/environment `prefers_reduced_motion()`.
- Fix FFmpeg video compression to use VFR frame sync (`-fps_mode vfr` / `-vsync vfr`) instead of passthrough for variable-frame-rate sources (PR #29).

## 3.9.2

- Stop sending a desktop toast notification on every individual completed upload.
- Improve upload failure messages in the Active Upload card, status bar, and warning notifications to show the main folder, filename, diagnosis category, error reason, and retry countdown or Error Center verification hint.

## 3.9.1

- Include the top-level main folder name (`📁 <folder>`) above the filename in Telegram upload captions so the author/source folder is always visible even for nested subfolders.

## 3.9.0

- Add a **Recheck folders** (`Reverificar pastas`) button in the desktop header and Folders tab to immediately prune deleted folders/files from the queue, release stale folder locks, and rescan monitored folders (works both while running and while stopped).
- Automatically detect deleted files and folders via watchdog (`on_deleted` / `on_moved`), periodic scans, and source open errors (`ENOENT`), clearing stale sequential/priority/paused folder locks and removing deleted folder cards without affecting sent history or unconfirmed deliveries.
- Detect incomplete downloads (empty files, POSIX sparse files, Windows sparse/write-locked files) during discovery and validation, deferring them quietly back to `waiting` instead of failing permanently.
- Sanitize `LD_LIBRARY_PATH` when launching external `ffmpeg`/`ffprobe` subprocesses from frozen Linux builds.

## 3.8.0

- Pipeline big-file (> 10 MiB) uploads in 512 KiB chunks using `SaveBigFilePartRequest` with configurable `upload_workers` (1–16) over the MTProto session.
- Persist 512 KiB part upload checkpoints in SQLite (`upload_checkpoints`, 12-hour TTL) so interrupted large uploads resume from already-uploaded parts instead of restarting from byte 0.
- Automatically invalidate stale or mismatched upload checkpoints when source files change, on `FilePartMissingError`, or when jobs complete or are cancelled.

## 3.7.0

- Keep uploads moving during encoding with folder priority or deterministic selection across folders. Preserve strict folder ordering as an option.
- Change ordering live. Persist queue and folder pauses, job priorities and next-file overrides without interrupting active uploads.
- Show actual delivery waits, current queue totals and measured pipeline ETAs. Preview a library and exclude items before starting without deleting the originals.
- Switch the desktop interface between Brazilian Portuguese and English without restarting.

## 3.6.0

- Use the system UI font in the Studio desktop design instead of bundled font files.
- Queue oversized videos during the startup scan and encode them continuously, independently of uploads and Telegram connectivity. Show separate pending counts and per-file encoding and upload states.
- Choose sequential delivery by folder or random delivery across folders in Settings. The active order is shown in the status bar.
- Switch between Light, Dark, and absolute-black Dark OLED in Settings. The theme applies immediately and is saved per profile without restarting monitoring.
- Diagnose scan, validation, encoding and upload failures in Central de Erros, with per-file history, related logs, and guarded individual or batch actions.

## 3.5.0

- Add a searchable offline queue with state and folder filters, paging, and guarded batch retries. Unconfirmed deliveries remain protected.
- Add paged history with filename, folder and date filters, plus links for Telegram receipts that belong to the configured destination.
- Add a health panel for connection, rate limits, retries, monitored folders, disk space, FFmpeg and NVENC, with a privacy-safe JSON export.
- Validate static and animated WebP using the appropriate FFmpeg demuxer, distinguish malformed or unsupported input, and send WebP as a document to preserve the original animation.
- Adopt the Studio desktop design and bundle its fonts. Show effective MiB limits and remove the upload-workers setting from the GUI because MTProto file transfer is serial.

## 3.4.0

- Persist discovery, delivery state, retry timing and Telegram receipts in SQLite while retaining legacy sent history. Startup and periodic reconciliation cover missed filesystem events. Unconfirmed final sends remain ambiguous rather than being blindly retried.
- Plan video compression in bytes, validate the actual output, and fall back from GPU to CPU where appropriate. Optional independently playable MP4 parts are sent serially with a durable manifest and a receipt for each part.
- Use the official Telethon upload path. `upload_workers` no longer controls transfers; `cryptg` accelerates encryption without adding upload connections.
- Expose queue and folder state in the desktop app and write rotating, credential-redacted JSON Lines diagnostics.
- Resolve profile state relative to the selected config file. Windows portable builds default to the executable directory; installer shortcuts use a per-user config under `%LOCALAPPDATA%\tgupsend`.
- Build Windows artifacts in fresh staging directories and embed the release version in the executable. The build does not stop running instances or deploy to an existing installation. FFmpeg and ffprobe remain external.
- Require patched `pyasn1` for the MTProto RSA dependency and patched `setuptools` in release builds.

Before updating a Windows installation, follow the [backup, migration and rollback procedure](README.pt.md#atualização-migração-e-reversão-no-windows). Do not restore a pre-upgrade database and resume monitoring before accounting for deliveries made after the backup.
