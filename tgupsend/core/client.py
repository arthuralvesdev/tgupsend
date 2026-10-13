"""
Telegram MTProto client wrapper using Telethon.
Features multi-worker chunk uploads, native C cryptg acceleration, and progress streaming.
"""

from __future__ import annotations

import os
import time
import asyncio
import logging
import threading
import importlib.util
from pathlib import Path
from typing import Optional, Set, Callable, Any, Dict
from threading import Event

from telethon import TelegramClient
from telethon.errors import RPCError, FloodWaitError
from telethon.tl.types import DocumentAttributeVideo

from tgupsend.core.compressor import format_bar


logger = logging.getLogger("TelegramUploader")


def has_cryptg() -> bool:
    """Returns True if the native C acceleration module 'cryptg' is installed."""
    return importlib.util.find_spec("cryptg") is not None


class TelegramMTProtoBot:
    SUPPORTED_IMAGES: Set[str] = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
    SUPPORTED_VIDEOS: Set[str] = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
    MAX_VIDEO_BYTES: int = 2_000 * 1024 * 1024
    MAX_PHOTO_BYTES: int = 10 * 1024 * 1024

    def __init__(
        self,
        token: str,
        chat_id: Any,
        api_id: Any,
        api_hash: str,
        session_name: str = "telegram_uploader",
        upload_workers: int = 4,
    ):
        self.token = str(token).strip()
        self.chat_id = self._norm(chat_id)
        try:
            self.api_id = int(str(api_id).strip())
        except (ValueError, TypeError):
            self.api_id = 0
        self.api_hash = str(api_hash).strip()
        self.upload_workers = int(upload_workers)
        self._connected = False

        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._loop_thread.start()

        client_api_id = self.api_id if self.api_id > 0 else 1
        client_api_hash = self.api_hash or "dummy"
        self.client = TelegramClient(session_name, client_api_id, client_api_hash, loop=self._loop)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _run(self, coro: Any) -> Any:
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result()

    @staticmethod
    def _norm(chat_id: Any) -> Any:
        try:
            return int(str(chat_id).strip())
        except ValueError:
            return str(chat_id).strip()

    def check_connection(self) -> bool:
        if self.api_id <= 0 or not self.token or self.token.startswith("YOUR_") or self.token.startswith("SEU_"):
            logger.error("Invalid or unconfigured Telegram credentials.")
            return False
        try:
            async def _connect():
                await self.client.start(bot_token=self.token)
                return await self.client.get_me()

            me = self._run(_connect())
            username = getattr(me, "username", "?")
            logger.info(f"Bot connected: @{username}")
            if has_cryptg():
                logger.info("cryptg active — accelerated upload enabled (native C)")
            else:
                logger.warning("cryptg NOT installed. Run: pip install cryptg")
            logger.info(f"Upload workers: {self.upload_workers} parallel connections")
            self._connected = True
            return True
        except Exception as e:
            logger.error(f"No MTProto connection: {e}")
            return False

    def send_message(self, text: str) -> bool:
        try:
            self._run(self.client.send_message(self.chat_id, text))
            return True
        except Exception as e:
            logger.error(f"Message sending error: {e}")
            return False

    def send_photo(self, path: str, caption: str = "") -> bool:
        return self._send(path, caption=caption, force_document=False)

    def send_video(
        self,
        path: str,
        caption: str = "",
        thumb_path: Optional[str] = None,
        video_meta: Optional[Dict[str, Any]] = None,
        on_progress: Optional[Callable[[int, int, float, int, str], None]] = None,
        stop_event: Optional[Event] = None,
    ) -> bool:
        size_mb = os.path.getsize(path) / (1024 ** 2)
        logger.info(f"Uploading video: {os.path.basename(path)} ({size_mb:.0f} MB)")
        return self._send(
            path,
            caption=caption,
            force_document=False,
            supports_streaming=True,
            thumb_path=thumb_path,
            video_meta=video_meta,
            on_progress=on_progress,
            stop_event=stop_event,
        )

    def send_document(
        self,
        path: str,
        caption: str = "",
        on_progress: Optional[Callable[[int, int, float, int, str], None]] = None,
        stop_event: Optional[Event] = None,
    ) -> bool:
        size_mb = os.path.getsize(path) / (1024 ** 2)
        logger.info(f"Uploading document: {os.path.basename(path)} ({size_mb:.0f} MB)")
        return self._send(
            path,
            caption=caption,
            force_document=True,
            on_progress=on_progress,
            stop_event=stop_event,
        )

    def _send(
        self,
        path: str,
        caption: str,
        force_document: bool,
        supports_streaming: bool = False,
        thumb_path: Optional[str] = None,
        video_meta: Optional[Dict[str, Any]] = None,
        on_progress: Optional[Callable[[int, int, float, int, str], None]] = None,
        stop_event: Optional[Event] = None,
    ) -> bool:
        attributes = None
        if video_meta and not force_document:
            attributes = [
                DocumentAttributeVideo(
                    duration=max(1, int(round(video_meta["duration"]))),
                    w=int(video_meta["width"]),
                    h=int(video_meta["height"]),
                    supports_streaming=supports_streaming,
                )
            ]

        total_bytes = max(os.path.getsize(path), 1)
        basename = os.path.basename(path)
        prog = {"last_pct": -1, "last_time": time.time(), "start_time": time.time()}

        def progress_callback(sent: int, total: int):
            if stop_event is not None and stop_event.is_set():
                raise InterruptedError("Upload interrupted by user stop request.")

            now = time.time()
            total = total or total_bytes
            pct = int((max(sent, 0) / max(total, 1)) * 100)
            elapsed = max(now - prog["start_time"], 0.001)
            speed = sent / elapsed / (1024 * 1024)
            bar = format_bar(sent, total)

            if on_progress is not None:
                try:
                    on_progress(sent, total, speed, pct, bar)
                except Exception:
                    pass

            if pct >= prog["last_pct"] + 10 or (now - prog["last_time"]) >= 60:
                logger.info(
                    f"Upload {basename}: {bar} "
                    f"({sent / (1024 ** 2):.0f}/{total / (1024 ** 2):.0f} MB | {speed:.1f} MB/s)"
                )
                prog["last_pct"] = pct
                prog["last_time"] = now

        for attempt in range(1, 4):
            if stop_event is not None and stop_event.is_set():
                return False

            try:
                prog["start_time"] = time.time()
                prog["last_pct"] = -1
                self._run(
                    self.client.send_file(
                        self.chat_id,
                        file=path,
                        caption=caption[:1024],
                        force_document=force_document,
                        supports_streaming=supports_streaming,
                        thumb=thumb_path,
                        attributes=attributes,
                        progress_callback=progress_callback,
                        workers=self.upload_workers,
                    )
                )
                elapsed = time.time() - prog["start_time"]
                speed = total_bytes / max(elapsed, 0.001) / (1024 * 1024)
                logger.info(
                    f"Upload finished: {basename} "
                    f"{format_bar(total_bytes, total_bytes)} "
                    f"| avg {speed:.1f} MB/s"
                )
                return True

            except InterruptedError:
                logger.info(f"Upload aborted by user: {basename}")
                return False
            except FloodWaitError as e:
                logger.warning(f"FloodWait: waiting {e.seconds}s...")
                time.sleep(e.seconds + 5)
            except RPCError as e:
                logger.error(f"RPC error '{basename}': {e}")
                if attempt < 3:
                    time.sleep(15 * attempt)
            except Exception as e:
                logger.error(f"Failure '{basename}': {e}")
                if attempt < 3:
                    time.sleep(15 * attempt)

        return False

    def file_type(self, path: str) -> str:
        ext = Path(path).suffix.lower()
        if ext in self.SUPPORTED_IMAGES:
            return "image"
        if ext in self.SUPPORTED_VIDEOS:
            return "video"
        return "unknown"

    def close(self) -> None:
        if hasattr(self, "client") and self.client is not None:
            try:
                self._run(self.client.disconnect())
            except Exception:
                pass
        if hasattr(self, "_loop") and self._loop.is_running():
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
                if hasattr(self, "_loop_thread") and self._loop_thread.is_alive():
                    self._loop_thread.join(timeout=3)
            except Exception:
                pass
            self._connected = False
