# `tgupsend` architecture

## Discovery and delivery

Watchdog events nominate supported paths; startup and periodic scans recover missed events. The initial scan records file size, modification time and encoding eligibility in SQLite before either queue starts. One encoding worker prepares oversized videos in order, without waiting for uploads, upload delays or Telegram connectivity. One delivery worker sends direct files and validated encoded files. Random mode picks among due files available to upload; sequential mode preserves queue order in the current directory and waits until its queued jobs are confirmed or cancelled before advancing. Encoding can still prepare files in later directories. Desktop and CLI share this engine; OS locks prevent two uploaders from using the same queue or Telethon session.

```mermaid
flowchart LR
    Events[Watchdog events] --> Scan[Discovery]
    Sweep[Startup and periodic scans] --> Scan
    Scan --> Queue[(SQLite WAL: history, jobs, parts)]
    Queue -->|Oversized videos| Encode[Serial FFmpeg worker]
    Encode -->|Validated part manifest| Queue
    Queue -->|Direct or encoded files| Sender[Serial delivery worker]
    Sender --> Upload[Telethon serial file upload]
    Upload --> Checkpoint[Persist sending checkpoint]
    Checkpoint --> Send[Final Telegram media RPC]
    Send --> Receipt[Positive Telegram message ID]
    Receipt --> Queue
    Send -->|Outcome unknown| Ambiguous[Ambiguous: check, never auto-resend]
```

Jobs are scoped to the bot and destination. A path revision is keyed by absolute path, size and modification time; a source is checked for stability and fingerprinted with SHA-256. A matching confirmed receipt for identical content in the same destination can avoid another upload. Legacy `sent_files` history stays in the database, but a legacy path row is not a Telegram receipt and does not contain the old file's content hash or destination. Keep historical paths and the intended destination consistent during migration; changing paths, content or destinations can change what qualifies for deduplication.

## Telegram acceptance boundary

Byte progress represents file transfer, not delivery. After uploading file blocks and before invoking the message-creating RPC, the sender records `uploading` in SQLite. The final request carries an operation identifier in the caption and a stable `random_id`. `sent` requires a positive message ID recorded in the database. A crash or lost response at that boundary can leave a message delivered remotely without a local receipt. On restart, interrupted work before the checkpoint can be processed again; undecided work at the checkpoint becomes `ambiguous`.

`Check Delivery` and automatic reconciliation seek positive evidence for an ambiguous operation without sending it again. Reconciliation searches a bounded message history; bot accounts may be denied access, or the marker may be outside the window or edited. No match is **not** proof of non-delivery. Ambiguous work remains unresolved rather than being blindly retried. This is not an exactly-once guarantee. Check the destination directly and retain the DB, staged parts and logs while investigating. Ordinary recoverable failures before acceptance can be retried, with backoff and Telegram flood-wait deferral.

For bot accounts, an operator can supply a known Telegram message ID in the dashboard. The client verifies that the message belongs to the configured destination, contains media and has the exact operation marker. Scheduled video-processing IDs do not prove that a message was published.

Files above 10 MiB are uploaded in 512 KiB blocks using `SaveBigFilePartRequest` with up to `upload_workers` (clamped to 1–16) pipelined in-flight requests over the MTProto session, while `cryptg` accelerates MTProto cryptography. Confirmed 512 KiB part bitsets and the generated `file_id` are checkpointed in SQLite (`upload_checkpoints`) keyed by `operation_id`, file path, size, and `mtime_ns` (with a 12-hour TTL). Interrupted big-file uploads resume from the last persisted blocks instead of restarting from byte 0; if the file changes on disk or Telegram reports `FilePartMissingError`, the checkpoint is invalidated automatically. Files up to 10 MiB continue to use Telethon's standard `upload_file` path.

## Media preparation and split manifests

The configuration names end in `_mb` for compatibility but sizes are MiB (`1 MiB = 1,048,576 bytes`). `max_file_size_mb` is clamped to the 2,000 MiB bot ceiling; a nonempty upload must fit the resulting hard byte cap. `target_size_mb` is a bitrate planning target below that cap, not a promise about the encoded file's exact size.

For an oversized video, the planner probes duration and streams, budgets for audio and MP4 overhead, and tries bounded encode attempts from the original with GPU-to-CPU fallback. A candidate is accepted only if its measured bytes fit the hard cap and its video, audio and duration pass probing and decoding checks. Failure does not replace or truncate the original.

`split_oversize` is off by default. When enabled and a single compressed file cannot fit, FFmpeg can produce multiple independently playable MP4s. A manifest of the ordered, validated files and their sizes is committed before sending any part. Parts are sent serially as separate Telegram messages, each with its own checkpoint and receipt. Restart skips confirmed parts; an uncertain part blocks advancement until it is resolved. A job enters history only after all parts are confirmed. This is not atomic across messages: the destination can already contain a prefix of a split video if later parts fail. Preserve `.tgupsend-parts` beside the database; persisted paths are absolute, so moving a profile with pending staged artifacts requires retaining those paths.

## Profiles, diagnostics and releases

Without an argument, a frozen portable build uses `config.json` beside the executable; source launches default to the working directory. A selected config file is the base for relative watched folders, database, session and log paths. Windows installer shortcuts supply the current user's `%LOCALAPPDATA%\tgupsend\config.json` explicitly. Keep SQLite and Telethon state on a durable writable local filesystem and back it up only after stopping all processes using that profile. See [the Windows migration and rollback procedure](../README.pt.md#atualização-migração-e-reversão-no-windows).

The GUI shows folder and job states; `uploader.log` is a rotating JSON Lines log. Capture the job/operation ID, state, timestamp, byte counts, FFmpeg/ffprobe versions and error when diagnosing a failure. Logs redact configured credentials, but can still contain filenames and local paths; review them before sharing. Never attach a live config, Telethon session, database, staged media or unreviewed log to a release or support report.

PyInstaller collects the Python application and its runtime libraries; only the public example config and icon are application data inputs. FFmpeg and ffprobe are installed separately and detected at runtime. The Windows PE resource derives its product version from `tgupsend.__version__`; Inno Setup names the installer from the staged executable's version. Release builds pin PyInstaller 6.22.3 in CI and the Windows script. `requirements.txt` still uses minimum versions and the separate `Pipfile.lock` is not used by those builds. The pin is not a complete reproducibility or dependency-security claim: record the resolved environment and review dependencies (including Python/Qt binaries, Telethon, `cryptg`, PyInstaller hooks and the installer compiler) before publishing. An externally supplied FFmpeg must be kept current by the operator.
