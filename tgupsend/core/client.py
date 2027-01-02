"""Bounded MTProto delivery with a durable checkpoint before SendMedia."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import logging
import mimetypes
import os
import stat
import threading
import time
from concurrent.futures import CancelledError
from pathlib import Path
from typing import Any, Callable, Coroutine, Literal, TypeVar

from telethon import TelegramClient, errors, helpers, utils
from telethon.sessions import Session
from telethon.tl import functions, types

from tgupsend.core.compressor import format_bar


logger = logging.getLogger("TelegramUploader")
DeliveryKind = Literal["retry", "permanent", "auth", "ambiguous", "cancelled"]
_Progress = Callable[[int, int, float, int, str], None]
_MediaKind = Literal["photo", "video", "document"]
_T = TypeVar("_T")


class DeliveryError(Exception):
    def __init__(self, kind: DeliveryKind, message: str, *, retry_after: float = 0, category: str | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after
        self.category = category or (
            "unconfirmed" if kind == "ambiguous" else "rate_limit" if retry_after else
            {"auth": "auth", "retry": "connection", "permanent": "rejected", "cancelled": "interrupted"}.get(kind, "unknown")
        )


def has_cryptg() -> bool:
    """Return whether the optional native C acceleration module is installed."""
    return importlib.util.find_spec("cryptg") is not None


def _open_nonblocking(path: str, flags: int) -> int:
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))


def _operation_key(operation_id: str) -> tuple[str, int]:
    key = hashlib.blake2b(
        operation_id.encode("utf-8", errors="surrogatepass"), digest_size=16, person=b"tgupsend-op-v1",
    ).digest()
    return f"[tgupsend:{key.hex()}]", int.from_bytes(key[:8], "little", signed=True) or 1


def _marked_id(message: Any, peer_id: int, marker: str) -> int | None:
    if (
        isinstance(message, types.Message)
        and isinstance(message.media, (types.MessageMediaPhoto, types.MessageMediaDocument))
        and not getattr(message, "video_processing_pending", False)
        and message.message.rpartition("\n")[2] == marker
        and utils.get_peer_id(message.peer_id) == peer_id
    ):
        return _positive_id(message.id)
    return None


def _positive_id(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def build_telethon_proxy(proxy_cfg: dict[str, Any] | None) -> dict[str, Any] | None:
    """Build a Telethon-compatible proxy dict, raising a clean DeliveryError if socks support is missing."""
    if not isinstance(proxy_cfg, dict) or not proxy_cfg.get("enabled"):
        return None
    if importlib.util.find_spec("python_socks") is None and importlib.util.find_spec("socks") is None:
        raise DeliveryError(
            "auth",
            "telegram.proxy: Proxy is enabled, but neither 'python-socks' nor 'PySocks' is installed.",
        )
    scheme = str(proxy_cfg.get("scheme", "socks5")).strip().lower()
    host = str(proxy_cfg.get("host", "")).strip()
    port = int(proxy_cfg.get("port", 1080))
    proxy: dict[str, Any] = {
        "proxy_type": scheme,
        "addr": host,
        "port": port,
        "rdns": True,
    }
    username = str(proxy_cfg.get("username", "")).strip()
    password = str(proxy_cfg.get("password", ""))
    if username:
        proxy["username"] = username
    if password:
        proxy["password"] = password
    return proxy


def truncate_caption_with_marker(caption: str, marker: str, max_utf16_units: int = 1024) -> str:
    """Truncate caption safely in UTF-16 code units while always preserving the delivery marker."""
    marker_units = len(marker.encode("utf-16-le")) // 2
    budget_units = max(0, max_utf16_units - marker_units - 1)
    if not caption or budget_units == 0:
        return marker
    raw_utf16 = caption.encode("utf-16-le", errors="replace")[: 2 * budget_units]
    prefix = raw_utf16.decode("utf-16-le", errors="ignore")
    return f"{prefix}\n{marker}" if prefix else marker


class _UploadRateLimiter:
    """Async token-bucket rate limiter that respects stop_event and keeps progress heartbeats alive."""

    def __init__(self, max_upload_kbps: int):
        self.bytes_per_sec = max(1, int(max_upload_kbps)) * 1024
        self._capacity = float(max(self.bytes_per_sec, 512 * 1024))
        self._tokens = self._capacity
        self._updated = time.monotonic()
        self._lock: Optional[asyncio.Lock] = None

    async def acquire(
        self,
        num_bytes: int,
        *,
        stop_event: threading.Event | None = None,
        on_wait: Callable[[], None] | None = None,
    ) -> None:
        if num_bytes <= 0:
            return
        if self._lock is None:
            self._lock = asyncio.Lock()
        while True:
            if stop_event is not None and stop_event.is_set():
                raise DeliveryError("cancelled", "telegram.prepare: Delivery cancelled during throttling.")
            async with self._lock:
                now = time.monotonic()
                elapsed = max(0.0, now - self._updated)
                self._updated = now
                self._tokens = min(self._capacity, self._tokens + elapsed * self.bytes_per_sec)
                if self._tokens >= num_bytes:
                    self._tokens -= num_bytes
                    return
                needed = num_bytes - self._tokens
                wait_s = needed / self.bytes_per_sec
            if on_wait is not None:
                on_wait()
            await asyncio.sleep(min(wait_s, 0.25))


_UNSET = object()


class TelegramMTProtoBot:
    SUPPORTED_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
    SUPPORTED_VIDEOS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
    MAX_FILE_BYTES = MAX_VIDEO_BYTES = 2_000 * 1024 * 1024
    MAX_PHOTO_BYTES = 10 * 1024 * 1024
    PART_SIZE_BYTES = 512 * 1024
    _BIG_FILE_THRESHOLD = 10 * 1024 * 1024
    _MAX_UPLOAD_WORKERS = 16
    UPLOAD_CHECKPOINT_TTL = 12 * 3600
    _CHECKPOINT_FLUSH_PARTS = 8
    _CHECKPOINT_FLUSH_INTERVAL = 2.0
    _RPC_TIMEOUT = 45
    _UPLOAD_TIMEOUT = 6 * 60 * 60
    _UPLOAD_IDLE_TIMEOUT = 90
    _STOP_POLL_INTERVAL = 0.2
    _DISCONNECT_TIMEOUT = 2
    _CLEANUP_TIMEOUT = 0.5
    _RECONCILE_LIMIT = 100
    _PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png"}

    def __init__(
        self,
        token: str,
        chat_id: Any,
        api_id: Any,
        api_hash: str,
        session_name: str | Session = "telegram_uploader",
        upload_workers: int = 4,
        checkpoint_store: Any = None,
        proxy: dict[str, Any] | None = None,
        max_upload_kbps: int = 0,
        topic_id: int | None = None,
    ):
        self.token = str(token).strip()
        self.chat_id = self._norm(chat_id)
        self.topic_id = topic_id
        try:
            self.api_id = int(str(api_id).strip())
        except (ValueError, TypeError):
            self.api_id = 0
        self.api_hash = str(api_hash or "").strip()
        self._connected = False
        self.connection_error: DeliveryError | None = None
        self._auth_lock = asyncio.Lock()
        self._lifecycle_lock = threading.Lock()
        self._closing = threading.Event()
        self.upload_workers = max(1, min(int(upload_workers), self._MAX_UPLOAD_WORKERS))
        self.checkpoint_store = checkpoint_store
        self.max_upload_kbps = max(0, int(max_upload_kbps or 0))
        self._rate_limiter = _UploadRateLimiter(self.max_upload_kbps) if self.max_upload_kbps > 0 else None
        telethon_proxy = build_telethon_proxy(proxy)
        client_kwargs: dict[str, Any] = {
            "request_retries": 0,
            "connection_retries": 0,
            "auto_reconnect": False,
            "flood_sleep_threshold": 0,
            "raise_last_call_error": True,
        }
        if telethon_proxy is not None:
            client_kwargs["proxy"] = telethon_proxy

        try:
            self.client = TelegramClient(
                session_name,
                max(self.api_id, 1),
                self.api_hash or "dummy",
                **client_kwargs,
            )
        except Exception:
            raise DeliveryError("auth", "telegram.auth: Could not open the MTProto session.") from None
        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self._run_loop, name="tgupsend-mtproto", daemon=True)
        self._loop_thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            tasks = asyncio.all_tasks(self._loop)
            for task in tasks:
                task.cancel()
            if tasks:
                done, _ = self._loop.run_until_complete(asyncio.wait(tasks, timeout=self._CLEANUP_TIMEOUT))
                for task in done:
                    if not task.cancelled():
                        task.exception()
            self._loop.close()
            asyncio.set_event_loop(None)

    def _run(
        self,
        coro: Coroutine[Any, Any, _T],
        *,
        timeout: float,
        stop_event: threading.Event | None = None,
        last_progress: Callable[[], float] | None = None,
    ) -> _T:
        with self._lifecycle_lock:
            if self._closing.is_set() or self._loop.is_closed() or threading.current_thread() is self._loop_thread:
                coro.close()
                raise DeliveryError("cancelled", "telegram.prepare: Delivery stopped before dispatch.")
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        deadline = time.monotonic() + timeout
        try:
            while not future.done():
                if stop_event is not None and stop_event.is_set():
                    self._check_stop(stop_event)
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    raise TimeoutError("deadline")
                if last_progress is not None:
                    idle_remaining = last_progress() + self._UPLOAD_IDLE_TIMEOUT - now
                    if idle_remaining <= 0:
                        raise DeliveryError("retry", "telegram.prepare: Upload stopped making progress.", category="timeout")
                    remaining = min(remaining, idle_remaining, self._STOP_POLL_INTERVAL)
                elif stop_event is not None:
                    remaining = min(remaining, self._STOP_POLL_INTERVAL)
                try:
                    return future.result(timeout=remaining)
                except TimeoutError:
                    if future.done():
                        break
            return future.result()
        finally:
            if not future.done():
                future.cancel()

    @staticmethod
    def _norm(chat_id: Any) -> Any:
        try:
            return int(str(chat_id).strip())
        except ValueError:
            return str(chat_id).strip()

    def _check_stop(self, stop_event: threading.Event | None) -> None:
        if self._closing.is_set() or (stop_event is not None and stop_event.is_set()):
            raise DeliveryError("cancelled", "telegram.prepare: Delivery cancelled before sending.")

    @staticmethod
    def _failure(exc: Exception, stage: str) -> DeliveryError:
        if isinstance(exc, DeliveryError):
            return exc
        prefix = f"telegram.{stage}: "
        if isinstance(exc, errors.FloodError):
            return DeliveryError("retry", prefix + "Telegram rate limit.", retry_after=getattr(exc, "seconds", 0))
        if stage == "send" and isinstance(exc, errors.RandomIdDuplicateError):
            return DeliveryError("ambiguous", prefix + "Telegram has already seen this delivery ID; verify the message.")
        if isinstance(exc, (
            errors.UnauthorizedError, errors.AuthKeyError, errors.AccessTokenInvalidError,
            errors.AccessTokenExpiredError, errors.ApiIdInvalidError, errors.ApiIdPublishedFloodError,
        )) or (stage != "send" and isinstance(exc, errors.AuthKeyNotFound)):
            return DeliveryError("auth", prefix + "Telegram rejected or revoked the bot authorization.")
        if isinstance(exc, (errors.InvalidDCError, errors.FilePartMissingError, errors.FileReferenceExpiredError)):
            return DeliveryError("retry", prefix + f"Telegram rejected the request ({type(exc).__name__}).")
        if isinstance(exc, errors.RPCError) and (
            isinstance(exc, (errors.BadRequestError, errors.ForbiddenError, errors.NotFoundError))
            or exc.code in (400, 403, 404, 406)
        ):
            return DeliveryError("permanent", prefix + f"Telegram rejected the request ({type(exc).__name__}).")
        if stage == "send":
            return DeliveryError("ambiguous", prefix + "No confirmed result for the media message.")
        if isinstance(exc, CancelledError):
            return DeliveryError("cancelled", prefix + "Delivery cancelled before sending.")
        if isinstance(exc, PermissionError):
            return DeliveryError("retry", prefix + "Local file is locked or access is denied.", category="access")
        if isinstance(exc, (FileNotFoundError, IsADirectoryError)):
            return DeliveryError("permanent", prefix + "Cannot open the local file.", category="access")
        if isinstance(exc, TimeoutError):
            return DeliveryError("retry", prefix + "Telegram operation timed out.", category="timeout")
        return DeliveryError("retry", prefix + "Telegram operation failed before sending.")

    async def _authenticate(self, *, verify: bool = False) -> None:
        bot_id, separator, secret = self.token.partition(":")
        if not (self.api_id > 0 and self.api_hash and separator and bot_id.isascii() and bot_id.isdecimal() and secret):
            raise DeliveryError("auth", "telegram.auth: Invalid or unconfigured bot credentials.")
        async with self._auth_lock:
            if self._connected and self.client.is_connected() and not verify:
                return
            self._connected = False
            try:
                if not self.client.is_connected():
                    await self.client.connect()
                me = await self.client.get_me()
                if me is None:
                    try:
                        me = await self.client.sign_in(bot_token=self.token)
                    except (errors.PhoneMigrateError, errors.NetworkMigrateError, errors.UserMigrateError):
                        # Telethon switched DCs, but request_retries=0 leaves the login to us.
                        me = await self.client.sign_in(bot_token=self.token)
            except Exception as exc:
                raise self._failure(exc, "auth") from None
            if not getattr(me, "bot", False) or str(getattr(me, "id", None)) != bot_id:
                raise DeliveryError("auth", "telegram.auth: Existing MTProto session does not match the configured bot.")
            self._connected = True

    async def _destination(self, chat_id: Any = None) -> Any:
        await self._authenticate()
        target = self.chat_id if chat_id is None else self._norm(chat_id)
        try:
            return await self.client.get_input_entity(target)
        except ValueError:
            raise DeliveryError("permanent", "telegram.prepare: Cannot resolve the Telegram destination.") from None

    def check_connection(self, stop_event: threading.Event | None = None) -> bool:
        async def verify():
            await self._authenticate(verify=True)
            await self._destination()

        try:
            self._run(verify(), timeout=self._RPC_TIMEOUT, stop_event=stop_event)
        except Exception as exc:
            failure = self._failure(exc, "auth")
            logger.warning("%s", failure)
            self.connection_error = failure
            return False
        self.connection_error = None
        return True

    def send_message(self, text: str, *, chat_id: Any = None, topic_id: Any = _UNSET) -> bool:
        effective_topic = self.topic_id if topic_id is _UNSET else topic_id

        async def send() -> None:
            peer = await self._destination(chat_id)
            kwargs = {"reply_to": effective_topic} if effective_topic is not None else {}
            await self.client.send_message(peer, text, **kwargs)

        try:
            self._run(send(), timeout=self._RPC_TIMEOUT)
            return True
        except Exception as exc:
            logger.warning("%s", self._failure(exc, "message"))
            return False

    def send_photo(
        self, path: str, caption: str = "", *, operation_id: str,
        before_commit: Callable[[], None], on_progress: _Progress | None = None,
        stop_event: threading.Event | None = None, checkpoint_store: Any = None,
        chat_id: Any = None, topic_id: Any = _UNSET,
    ) -> int:
        return self._send(
            path, caption, "photo", operation_id, before_commit, on_progress, stop_event,
            checkpoint_store=checkpoint_store, chat_id=chat_id, topic_id=topic_id,
        )

    def send_video(
        self, path: str, caption: str = "", thumb_path: str | None = None,
        video_meta: dict[str, Any] | None = None, on_progress: _Progress | None = None,
        stop_event: threading.Event | None = None, *, operation_id: str,
        before_commit: Callable[[], None], checkpoint_store: Any = None,
        chat_id: Any = None, topic_id: Any = _UNSET,
    ) -> int:
        return self._send(
            path, caption, "video", operation_id, before_commit, on_progress, stop_event,
            thumb_path=thumb_path, video_meta=video_meta, checkpoint_store=checkpoint_store,
            chat_id=chat_id, topic_id=topic_id,
        )

    def send_document(
        self, path: str, caption: str = "", on_progress: _Progress | None = None,
        stop_event: threading.Event | None = None, *, operation_id: str,
        before_commit: Callable[[], None], checkpoint_store: Any = None,
        chat_id: Any = None, topic_id: Any = _UNSET,
    ) -> int:
        return self._send(
            path, caption, "document", operation_id, before_commit, on_progress, stop_event,
            checkpoint_store=checkpoint_store, chat_id=chat_id, topic_id=topic_id,
        )

    def send_photo_album(
        self,
        items: list[dict[str, Any]],
        *,
        stop_event: threading.Event | None = None,
        checkpoint_store: Any = None,
        chat_id: Any = None,
        topic_id: Any = _UNSET,
    ) -> dict[str, int]:
        """Send up to 10 photos as a single Telegram album, returning {operation_id: message_id}."""
        self._check_stop(stop_event)
        if not items or len(items) > 10:
            raise DeliveryError("permanent", "telegram.prepare: Album must contain between 1 and 10 items.")
        if checkpoint_store is None:
            checkpoint_store = self.checkpoint_store

        prepared_items: list[tuple[str, str, int, Any, str, Callable[[], None]]] = []
        peer = None
        last_progress = time.monotonic()

        def noop_progress(_sent: int, _total: int) -> None:
            nonlocal last_progress
            last_progress = time.monotonic()

        for item in items:
            op_id = item["operation_id"]
            if not op_id:
                raise DeliveryError("permanent", "telegram.prepare: Missing delivery operation ID.")
            marker, random_id = _operation_key(op_id)
            marked_caption = truncate_caption_with_marker(item.get("caption", ""), marker)
            source_path = Path(item["path"])
            item_peer, media = self._run(
                self._prepare_media(
                    source_path, "photo", op_id, noop_progress, stop_event, None, None,
                    checkpoint_store=checkpoint_store, chat_id=chat_id,
                ),
                timeout=self._UPLOAD_TIMEOUT, stop_event=stop_event, last_progress=lambda: last_progress,
            )
            peer = item_peer
            prepared_items.append((op_id, marker, random_id, media, marked_caption, item["before_commit"]))

        effective_topic = self.topic_id if topic_id is _UNSET else topic_id
        reply_to = types.InputReplyToMessage(reply_to_msg_id=effective_topic) if effective_topic is not None else None
        multi_media = [
            types.InputSingleMedia(media=media, random_id=random_id, message=marked_caption)
            for _, _, random_id, media, marked_caption, _ in prepared_items
        ]
        request = functions.messages.SendMultiMediaRequest(
            peer=peer, multi_media=multi_media, reply_to=reply_to,
        )
        self._check_stop(stop_event)
        for _, _, _, _, _, before_commit in prepared_items:
            try:
                before_commit()
            except Exception:
                raise DeliveryError(
                    "retry", "telegram.checkpoint: Could not persist the delivery checkpoint.", category="storage",
                ) from None

        async def send() -> dict[str, int]:
            self._check_stop(stop_event)
            result = await self.client(request)
            receipts: dict[str, int] = {}
            updates = ()
            if isinstance(result, (types.Updates, types.UpdatesCombined)):
                updates = result.updates
            elif isinstance(result, types.UpdateShort):
                updates = (result.update,)
            by_random = {random_id: op_id for op_id, _, random_id, _, _, _ in prepared_items}
            by_marker = {marker: op_id for op_id, marker, _, _, _, _ in prepared_items}
            peer_id = utils.get_peer_id(peer)
            for update in updates:
                if isinstance(update, types.UpdateMessageID) and update.random_id in by_random:
                    msg_id = _positive_id(update.id)
                    if msg_id is not None:
                        receipts[by_random[update.random_id]] = msg_id
                elif isinstance(update, (types.UpdateNewMessage, types.UpdateNewChannelMessage)):
                    for marker, op_id in by_marker.items():
                        if op_id not in receipts:
                            matched = _marked_id(update.message, peer_id, marker)
                            if matched is not None:
                                receipts[op_id] = matched
            if len(receipts) != len(prepared_items):
                raise DeliveryError("ambiguous", "telegram.send: Telegram did not confirm all album message IDs.")
            return receipts

        try:
            receipts = self._run(send(), timeout=self._RPC_TIMEOUT)
        except DeliveryError as exc:
            if exc.kind == "permanent":
                for op_id, *_ in prepared_items:
                    self._clear_checkpoint(checkpoint_store, op_id)
            raise
        except Exception as exc:
            failure = self._failure(exc, "send")
            if failure.kind == "auth" or isinstance(exc, errors.InvalidDCError):
                self._connected = False
            raise failure from None
        for op_id, *_ in prepared_items:
            self._clear_checkpoint(checkpoint_store, op_id)
        return receipts

    @staticmethod
    def _clear_checkpoint(checkpoint_store: Any, operation_id: str) -> None:
        if checkpoint_store is None:
            return
        try:
            checkpoint_store.delete_upload_checkpoint(operation_id)
        except Exception:
            pass

    def _send(
        self, path: str, caption: str, kind: _MediaKind, operation_id: str,
        before_commit: Callable[[], None], on_progress: _Progress | None,
        stop_event: threading.Event | None, *, thumb_path: str | None = None,
        video_meta: dict[str, Any] | None = None, checkpoint_store: Any = None,
        chat_id: Any = None, topic_id: Any = _UNSET,
    ) -> int:
        self._check_stop(stop_event)
        if not operation_id:
            raise DeliveryError("permanent", "telegram.prepare: Missing delivery operation ID.")
        if checkpoint_store is None:
            checkpoint_store = self.checkpoint_store
        marker, random_id = _operation_key(operation_id)
        marked_caption = truncate_caption_with_marker(caption, marker)
        start = last_progress = last_log = time.monotonic()
        last_sent = 0
        resumed_bytes = 0
        last_pct = -10
        source_path = Path(path)
        name = source_path.name

        def note_resumed(already_sent: int) -> None:
            nonlocal resumed_bytes, last_sent, last_progress
            resumed_bytes = already_sent
            last_sent = already_sent
            last_progress = time.monotonic()

        def progress(sent: int, total: int) -> None:
            nonlocal last_progress, last_sent, last_log, last_pct
            now = time.monotonic()
            if sent > last_sent:
                last_sent = sent
                last_progress = now
            self._check_stop(stop_event)
            pct = sent * 100 // total
            if on_progress is None and pct < last_pct + 10 and now - last_log < 60:
                return
            transferred = max(0, sent - resumed_bytes)
            speed = transferred / max(now - start, 0.001) / (1024 * 1024)
            bar = format_bar(sent, total)
            if on_progress is not None:
                try:
                    on_progress(sent, total, speed, pct, bar)
                except Exception:
                    pass
            if pct >= last_pct + 10 or now - last_log >= 60:
                logger.info("Upload %s: %s | %.1f MiB/s", name, bar, speed)
                last_pct, last_log = pct, now

        def touch_progress() -> None:
            nonlocal last_progress
            last_progress = time.monotonic()

        try:
            peer, media = self._run(
                self._prepare_media(
                    source_path, kind, operation_id, progress, stop_event, thumb_path, video_meta,
                    checkpoint_store=checkpoint_store, on_resume=note_resumed, on_wait=touch_progress, chat_id=chat_id,
                ),
                timeout=self._UPLOAD_TIMEOUT, stop_event=stop_event, last_progress=lambda: last_progress,
            )
        except DeliveryError as exc:
            if exc.kind == "permanent":
                self._clear_checkpoint(checkpoint_store, operation_id)
            raise
        except Exception as exc:
            if isinstance(exc, errors.FilePartMissingError):
                self._clear_checkpoint(checkpoint_store, operation_id)
            failure = self._failure(exc, "prepare")
            if failure.kind == "auth" or isinstance(exc, errors.InvalidDCError):
                self._connected = False
            if failure.kind == "permanent":
                self._clear_checkpoint(checkpoint_store, operation_id)
            raise failure from None

        effective_topic = self.topic_id if topic_id is _UNSET else topic_id
        reply_to = types.InputReplyToMessage(reply_to_msg_id=effective_topic) if effective_topic is not None else None
        request = functions.messages.SendMediaRequest(
            peer, media, marked_caption, reply_to=reply_to, random_id=random_id,
        )
        self._check_stop(stop_event)
        try:
            before_commit()
        except Exception:
            raise DeliveryError("retry", "telegram.checkpoint: Could not persist the delivery checkpoint.",
                                category="storage") from None

        async def send() -> int:
            self._check_stop(stop_event)
            result = await self.client(request)
            message_id = self._receipt_id(request, result, marker)
            if message_id is None:
                raise DeliveryError("ambiguous", "telegram.send: Telegram did not return a confirmed message ID.")
            return message_id

        try:
            message_id = self._run(send(), timeout=self._RPC_TIMEOUT)
        except DeliveryError as exc:
            if exc.kind == "permanent":
                self._clear_checkpoint(checkpoint_store, operation_id)
            raise
        except Exception as exc:
            if isinstance(exc, errors.FilePartMissingError):
                self._clear_checkpoint(checkpoint_store, operation_id)
            failure = self._failure(exc, "send")
            if failure.kind == "auth" or isinstance(exc, errors.InvalidDCError):
                self._connected = False
            if failure.kind == "permanent":
                self._clear_checkpoint(checkpoint_store, operation_id)
            raise failure from None
        self._clear_checkpoint(checkpoint_store, operation_id)
        return message_id

    async def _upload_big_file(
        self,
        source: Any,
        *,
        path: Path,
        name: str,
        size: int,
        mtime_ns: int,
        operation_id: str,
        progress: Callable[[int, int], None],
        stop_event: threading.Event | None,
        checkpoint_store: Any,
        on_resume: Callable[[int], None] | None,
        on_wait: Callable[[], None] | None = None,
    ) -> types.InputFileBig:
        part_size = self.PART_SIZE_BYTES
        total_parts = (size + part_size - 1) // part_size
        loaded = None
        if checkpoint_store is not None:
            try:
                loaded = checkpoint_store.load_upload_checkpoint(
                    operation_id, str(path), size, mtime_ns, part_size, total_parts,
                    ttl=self.UPLOAD_CHECKPOINT_TTL,
                )
            except Exception:
                loaded = None
        if loaded is not None:
            file_id, uploaded_bits, created_at = loaded
        else:
            file_id = helpers.generate_random_long()
            uploaded_bits = bytearray((total_parts + 7) // 8)
            created_at = time.time()

        pending_parts: list[int] = []
        uploaded_bytes = 0
        for part_index in range(total_parts):
            part_len = min(part_size, size - part_index * part_size)
            if (uploaded_bits[part_index >> 3] >> (part_index & 7)) & 1:
                uploaded_bytes += part_len
            else:
                pending_parts.append(part_index)

        if uploaded_bytes > 0:
            logger.info(
                "Resuming upload %s: %d/%d parts already uploaded.",
                name, total_parts - len(pending_parts), total_parts,
            )
            if on_resume is not None:
                on_resume(uploaded_bytes)
            progress(uploaded_bytes, size)

        if not pending_parts:
            return types.InputFileBig(file_id, total_parts, name)

        dirty_parts = 0
        last_flush = time.monotonic()

        def flush(*, force: bool = False) -> None:
            nonlocal dirty_parts, last_flush
            if checkpoint_store is None or dirty_parts == 0:
                return
            now = time.monotonic()
            if not force and dirty_parts < self._CHECKPOINT_FLUSH_PARTS and (now - last_flush) < self._CHECKPOINT_FLUSH_INTERVAL:
                return
            try:
                checkpoint_store.save_upload_checkpoint(
                    operation_id, str(path), size, mtime_ns, file_id, part_size, total_parts,
                    uploaded_bits, created_at,
                )
                dirty_parts = 0
                last_flush = now
            except Exception:
                pass

        part_iter = iter(pending_parts)

        async def worker() -> None:
            nonlocal uploaded_bytes, dirty_parts
            while True:
                self._check_stop(stop_event)
                try:
                    part_index = next(part_iter)
                except StopIteration:
                    return
                offset = part_index * part_size
                expected_len = min(part_size, size - offset)
                source.seek(offset)
                chunk = source.read(expected_len)
                if len(chunk) != expected_len:
                    raise DeliveryError("retry", "telegram.prepare: File changed during the upload.", category="changed")
                if self._rate_limiter is not None:
                    await self._rate_limiter.acquire(len(chunk), stop_event=stop_event, on_wait=on_wait)
                ok = await self.client(
                    functions.upload.SaveBigFilePartRequest(file_id, part_index, total_parts, chunk)
                )
                if not ok:
                    raise DeliveryError("retry", "telegram.prepare: Telegram rejected an uploaded file part.")
                uploaded_bits[part_index >> 3] |= 1 << (part_index & 7)
                uploaded_bytes += expected_len
                dirty_parts += 1
                flush()
                progress(uploaded_bytes, size)

        worker_count = min(self.upload_workers, len(pending_parts))
        tasks = [asyncio.create_task(worker()) for _ in range(worker_count)]
        first_error: BaseException | None = None
        try:
            pending_tasks = set(tasks)
            while pending_tasks:
                done, pending_tasks = await asyncio.wait(pending_tasks, return_when=asyncio.FIRST_EXCEPTION)
                for task in done:
                    if task.cancelled():
                        continue
                    exc = task.exception()
                    if exc is not None and first_error is None:
                        first_error = exc
                if first_error is not None:
                    for task in pending_tasks:
                        task.cancel()
                    if pending_tasks:
                        await asyncio.gather(*pending_tasks, return_exceptions=True)
                    raise first_error
        except BaseException as exc:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if (
                isinstance(exc, errors.FilePartMissingError)
                or (isinstance(exc, DeliveryError) and (exc.category == "changed" or exc.kind == "permanent"))
            ):
                self._clear_checkpoint(checkpoint_store, operation_id)
            else:
                flush(force=True)
            raise
        flush(force=True)
        return types.InputFileBig(file_id, total_parts, name)

    async def _prepare_media(
        self, path: Path, kind: _MediaKind, operation_id: str, progress: Callable[[int, int], None],
        stop_event: threading.Event | None, thumb_path: str | None, video_meta: dict[str, Any] | None,
        *, checkpoint_store: Any = None, on_resume: Callable[[int], None] | None = None,
        on_wait: Callable[[], None] | None = None,
        chat_id: Any = None,
    ) -> tuple[Any, Any]:
        self._check_stop(stop_event)
        name = path.name.encode("utf-8", errors="replace").decode("utf-8")
        with open(path, "rb", opener=_open_nonblocking) as source:
            initial = os.fstat(source.fileno())
            size = initial.st_size
            if not stat.S_ISREG(initial.st_mode) or not 0 < size <= self.MAX_FILE_BYTES:
                raise DeliveryError("permanent", "telegram.prepare: File is empty, not regular, or exceeds the MTProto bot limit.")
            if kind == "photo" and (size > self.MAX_PHOTO_BYTES or path.suffix.lower() not in self._PHOTO_EXTENSIONS):
                kind = "document"
            peer = await self._destination(chat_id)
            self._check_stop(stop_event)
            if size > self._BIG_FILE_THRESHOLD:
                file = await self._upload_big_file(
                    source,
                    path=path,
                    name=name,
                    size=size,
                    mtime_ns=initial.st_mtime_ns,
                    operation_id=operation_id,
                    progress=progress,
                    stop_event=stop_event,
                    checkpoint_store=checkpoint_store,
                    on_resume=on_resume,
                    on_wait=on_wait,
                )
                current = os.fstat(source.fileno())
                if current.st_size != size or current.st_mtime_ns != initial.st_mtime_ns:
                    self._clear_checkpoint(checkpoint_store, operation_id)
                    raise DeliveryError("retry", "telegram.prepare: File changed during the upload.", category="changed")
            else:
                if self._rate_limiter is not None:
                    await self._rate_limiter.acquire(size, stop_event=stop_event, on_wait=on_wait)
                file = await self.client.upload_file(
                    source, file_size=size, file_name=name, part_size_kb=512, progress_callback=progress,
                )
                current = os.fstat(source.fileno())
                if source.tell() != size or current.st_size != size or current.st_mtime_ns != initial.st_mtime_ns:
                    raise DeliveryError("retry", "telegram.prepare: File changed during the upload.", category="changed")

        self._check_stop(stop_event)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        filename = types.DocumentAttributeFilename(name)
        if kind == "photo":
            media = types.InputMediaUploadedPhoto(file)
            fallback_errors = (
                errors.ImageProcessFailedError, errors.PhotoContentTypeInvalidError,
                errors.PhotoExtInvalidError, errors.PhotoInvalidDimensionsError, errors.MediaInvalidError,
            )
        elif kind == "video":
            duration, width, height = 0.0, 1, 1
            if video_meta:
                duration, width, height = video_meta["duration"], video_meta["width"], video_meta["height"]
            thumb = await self.client.upload_file(thumb_path, part_size_kb=512) if thumb_path else None
            media = types.InputMediaUploadedDocument(
                file, mime, [filename, types.DocumentAttributeVideo(duration, width, height, supports_streaming=True)],
                thumb=thumb,
            )
            fallback_errors = (errors.VideoContentTypeInvalidError, errors.MediaInvalidError)

        if kind != "document":
            self._check_stop(stop_event)
            try:
                # UploadMedia validates the chosen presentation without creating a message.
                staged = await self.client(functions.messages.UploadMediaRequest(peer, media))
            except fallback_errors:
                logger.info("Telegram rejected the %s presentation; using a document.", kind)
            else:
                prepared = utils.get_input_media(staged)
                if isinstance(prepared, (types.InputMediaPhoto, types.InputMediaDocument)):
                    return peer, prepared
                raise DeliveryError("retry", "telegram.prepare: Telegram did not return usable staged media.")
        return peer, types.InputMediaUploadedDocument(file, mime, [filename], force_file=True)

    @staticmethod
    def _receipt_id(request: functions.messages.SendMediaRequest, result: Any, marker: str) -> int | None:
        if isinstance(result, types.UpdateShortSentMessage):
            return _positive_id(result.id)
        if isinstance(result, types.UpdateShort):
            updates = (result.update,)
        elif isinstance(result, (types.Updates, types.UpdatesCombined)):
            updates = result.updates
        else:
            return None
        matched = None
        if any(isinstance(update, types.UpdateNewScheduledMessage) for update in updates):
            return None  # scheduled IDs are not published message IDs
        for update in updates:
            if isinstance(update, types.UpdateMessageID) and update.random_id == request.random_id:
                return _positive_id(update.id)
            if isinstance(update, (types.UpdateNewMessage, types.UpdateNewChannelMessage)):
                media_id = _marked_id(update.message, utils.get_peer_id(request.peer), marker)
                if media_id is not None:
                    matched = media_id
        return matched

    def reconcile(self, operation_id: str, message_id: int | None = None, *, chat_id: Any = None) -> int | None:
        """Verify the supplied receipt or look in recent history. None never proves absence."""
        if not operation_id or (message_id is not None and _positive_id(message_id) is None):
            return None
        marker, _ = _operation_key(operation_id)

        async def find() -> int | None:
            peer = await self._destination(chat_id)
            peer_id = utils.get_peer_id(peer)
            if message_id is not None:
                message = await self.client.get_messages(peer, ids=message_id)
                return message_id if _marked_id(message, peer_id, marker) == message_id else None
            async for message in self.client.iter_messages(peer, limit=self._RECONCILE_LIMIT):
                if (matched := _marked_id(message, peer_id, marker)) is not None:
                    return matched
            return None

        try:
            return self._run(find(), timeout=self._RPC_TIMEOUT)
        except errors.FloodError as exc:
            raise self._failure(exc, "reconcile") from None
        except Exception:
            # Telegram normally disallows getHistory for bots. Missing/unsupported is unknown.
            return None

    def file_type(self, path: str) -> str:
        ext = Path(path).suffix.lower()
        if ext in self.SUPPORTED_IMAGES:
            return "image"
        if ext in self.SUPPORTED_VIDEOS:
            return "video"
        return "unknown"

    async def _shutdown(self) -> None:
        try:
            task = asyncio.ensure_future(self.client.disconnect())
            await asyncio.wait((task,), timeout=self._DISCONNECT_TIMEOUT)
            if task.done():
                task.result()
            else:
                task.cancel()
        except Exception:
            pass
        finally:
            self._loop.stop()

    def close(self) -> None:
        with self._lifecycle_lock:
            if self._closing.is_set():
                return
            self._closing.set()
            self._connected = False
            self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self._shutdown()))
        if threading.current_thread() is not self._loop_thread:
            self._loop_thread.join(timeout=self._DISCONNECT_TIMEOUT + self._CLEANUP_TIMEOUT + 0.5)
