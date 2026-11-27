# Changelog

## 3.4.0

- Persist discovery, delivery state, retry timing and Telegram receipts in SQLite while retaining legacy sent history. Startup and periodic reconciliation cover missed filesystem events. Unconfirmed final sends remain ambiguous rather than being blindly retried.
- Plan video compression in bytes, validate the actual output, and fall back from GPU to CPU where appropriate. Optional independently playable MP4 parts are sent serially with a durable manifest and a receipt for each part.
- Use the official Telethon upload path. `upload_workers` no longer controls transfers; `cryptg` accelerates encryption without adding upload connections.
- Expose queue and folder state in the desktop app and write rotating, credential-redacted JSON Lines diagnostics.
- Resolve profile state relative to the selected config file. Windows portable builds default to the executable directory; installer shortcuts use a per-user config under `%LOCALAPPDATA%\tgupsend`.
- Build Windows artifacts in fresh staging directories and embed the release version in the executable. The build does not stop running instances or deploy to an existing installation. FFmpeg and ffprobe remain external.
- Require patched `pyasn1` for the MTProto RSA dependency and patched `setuptools` in release builds.

Before updating a Windows installation, follow the [backup, migration and rollback procedure](README.pt.md#atualização-migração-e-reversão-no-windows). Do not restore a pre-upgrade database and resume monitoring before accounting for deliveries made after the backup.
