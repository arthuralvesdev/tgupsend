"""
Configuration management and logging setup for tgupsend.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from collections import deque
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from threading import Lock
from typing import Dict, List, Any, Optional, Set
from urllib.parse import quote

from tgupsend.core.events import EventEmitter, EventType
from tgupsend.core.recovery import operation_context


_MIB = 1024 ** 2
_TELEGRAM_MAX_FILE_MB = 2000  # Bot upload part-count limit at 512 KiB per part.


class ConfigError(ValueError):
    """Invalid configuration file or a file that could not be read or saved."""


THEMES = {"light": "Light", "dark": "Dark", "dark_oled": "Dark OLED"}
LANGUAGES = {"pt_BR": "Português (Brasil)", "en": "English"}
UPLOAD_ORDERS = ("priority", "folder", "productive")


def normalize_upload_order(value: str) -> str:
    return "productive" if value == "random" else value


class PathExclusions:
    """Match an exact excluded file or directory, or any of its descendants."""

    def __init__(self, paths=()):
        self.paths = {os.path.normcase(os.path.abspath(path)) for path in paths}

    def __contains__(self, path: str) -> bool:
        if not self.paths:
            return False
        path = os.path.normcase(os.path.abspath(path))
        while True:
            if path in self.paths:
                return True
            parent = os.path.dirname(path)
            if parent == path:
                return False
            path = parent


PROXY_SCHEMES = ("socks5", "http")
DEFAULT_PROXY: Dict[str, Any] = {
    "enabled": False,
    "scheme": "socks5",
    "host": "",
    "port": 1080,
    "username": "",
    "password": "",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "bot_token": "YOUR_BOT_TOKEN_HERE",
    "chat_id": "YOUR_CHAT_ID_HERE",
    "topic_id": None,
    "folder_routes": {},
    "telegram_api_id": "YOUR_API_ID",
    "telegram_api_hash": "YOUR_API_HASH",
    "telegram_session_name": "telegram_uploader",
    "proxy": dict(DEFAULT_PROXY),
    "watch_folder": "./monitorar",
    "max_file_size_mb": _TELEGRAM_MAX_FILE_MB,
    "target_size_mb": 1900,
    "split_oversize": False,
    "encoder": "auto",
    "db_file": "sent_files.db",
    "log_file": "uploader.log",
    "folder_idle_seconds": 0,
    "reconciliation_interval_seconds": 120,
    "file_stable_seconds": 10,
    "file_stable_checks": 3,
    "delay_between_uploads": 1,
    "upload_order": "priority",
    "excluded_paths": [],
    "upload_workers": 4,
    "caption_template": "",
    "group_photos_as_album": False,
    "max_upload_kbps": 0,
    "schedule_enabled": False,
    "schedule_start": "00:00",
    "schedule_end": "23:59",
    "enable_notifications": True,
    "ignored_folders": ["Screens"],
    "autostart_on_boot": False,
    "start_minimized": False,
    "theme": "dark",
    "language": "pt_BR",
}


def resolve_config_path(config_file: str | os.PathLike[str] | None = None) -> str:
    """Keep source defaults in CWD and frozen defaults beside the executable."""
    if config_file is not None:
        return os.path.abspath(os.fsdecode(config_file))
    directory = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.getcwd()
    return os.path.abspath(os.path.join(directory, "config.json"))


def _watch_paths(cfg: Dict[str, Any]) -> List[str]:
    for key in ("watch_folders", "watch_folder"):
        raw = cfg.get(key)
        if isinstance(raw, str):
            raw = raw.split(";")
        if isinstance(raw, (list, tuple, set)):
            paths = [
                path for item in raw
                if isinstance(item, (str, os.PathLike)) and (path := os.fsdecode(item).strip())
            ]
            if paths:
                return paths
    return []


def get_configured_watch_folders(cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    """Return watch paths as configured, retaining relative paths for editing."""
    return (_watch_paths(cfg) if cfg else []) or [DEFAULT_CONFIG["watch_folder"]]


def get_watch_folders(cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    """Return absolute watch directories, relative to CWD unless already resolved."""
    return [os.path.abspath(path) for path in get_configured_watch_folders(cfg)]


def resolve_profile_paths(config_file: str | os.PathLike[str] | None, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Copy the settings with runtime data paths relative to the selected config file."""
    directory = os.path.dirname(resolve_config_path(config_file))
    runtime = dict(cfg)
    for key in ("db_file", "log_file", "telegram_session_name"):
        path = cfg.get(key, DEFAULT_CONFIG[key])
        if not isinstance(path, (str, os.PathLike)):
            raise ConfigError(f"Parameter '{key}' must be a filesystem path.")
        runtime[key] = os.path.abspath(os.path.join(directory, os.fsdecode(path) or DEFAULT_CONFIG[key]))
    paths = get_configured_watch_folders(cfg)
    runtime["watch_folders"] = [os.path.abspath(os.path.join(directory, path)) for path in paths]
    runtime["excluded_paths"] = [os.path.abspath(os.path.join(directory, path))
                                 for path in cfg.get("excluded_paths", ())]
    runtime["watch_folder"] = runtime["watch_folders"][0]
    return runtime


def get_ignored_folders(cfg: Optional[Dict[str, Any]] = None) -> Set[str]:
    """Returns normalized lowercase set of ignored folder names from config."""
    if not cfg or "ignored_folders" not in cfg:
        return {"screens"}
    raw = cfg["ignored_folders"]
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",") if x.strip()]
        return {x.lower() for x in items}
    if isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if str(x).strip()]
        return {x.lower() for x in items}
    return {"screens"}


_CREDENTIAL_KEYS = ("bot_token", "chat_id", "telegram_api_id", "telegram_api_hash")
_ENV_CREDENTIAL_MAP = (
    ("bot_token", "TGUPSEND_BOT_TOKEN"),
    ("telegram_api_id", "TGUPSEND_API_ID"),
    ("telegram_api_hash", "TGUPSEND_API_HASH"),
)
REQUIRED_CONFIG_KEYS = (*_CREDENTIAL_KEYS, "watch_folder")

_REDACTED = "[REDACTED]"
_TOKEN_PATTERN = re.compile(r"(?<!\d)(?:bot)?\d{5,}(?::|%3[aA])[A-Za-z0-9_-]{20,}")
_LABELED_SECRET_PATTERN = re.compile(
    r"""(?P<label>\b(?:authorization|(?:bot_)?token|(?:telegram_)?api_(?:id|hash)|"""
    r"""chat_id|(?:telegram_)?(?:password|phone|session_string)|auth_key)\b["']?[ \t]*[:=][ \t]*)"""
    r"""(?:(?:bearer|basic|bot)[ \t]+)?(?:b?"(?:\\.|[^\r\n"\\])*"|b?'(?:\\.|[^\r\n'\\])*'"""
    r"""|\[REDACTED\]|[^\s,;\]}&]+)""",
    re.IGNORECASE,
)
_secrets_lock = Lock()
_registered_secrets: set[str] = set()
_registered_pattern: Optional[re.Pattern[str]] = None


def _configured_text(value: Any) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return ""
    try:
        text = str(value).strip()
    except ValueError:
        return ""
    return "" if text.startswith(("YOUR_", "SEU_")) else text


def _env_credentials() -> Dict[str, str]:
    values: Dict[str, str] = {}
    for key, env_var in _ENV_CREDENTIAL_MAP:
        raw = os.environ.get(env_var)
        if raw is not None:
            stripped = raw.strip()
            if stripped:
                values[key] = stripped
    return values


def _apply_env_overrides(cfg: Dict[str, Any], *, strict: bool = True) -> Dict[str, Any]:
    env_vals = _env_credentials()
    if not env_vals:
        return cfg
    register_log_secrets(env_vals)
    if strict and "telegram_api_id" in env_vals:
        try:
            if int(env_vals["telegram_api_id"]) <= 0:
                raise ValueError
        except ValueError:
            raise ConfigError("Environment variable 'TGUPSEND_API_ID' must be a positive integer.") from None
    updated = dict(cfg)
    updated.update(env_vals)
    return updated


def _harden_config_permissions(path: str) -> None:
    if os.name != "posix":
        return
    try:
        mode = os.stat(path).st_mode
        if mode & 0o077:
            os.chmod(path, 0o600)
    except OSError:
        pass


def register_log_secrets(cfg: Dict[str, Any]) -> None:
    """Redact configured credentials, retaining old values for in-flight records after reload."""
    global _registered_pattern
    secrets = set()
    sources = [cfg]
    env_vals = _env_credentials()
    if env_vals:
        sources.append(env_vals)
    for source in sources:
        for key in _CREDENTIAL_KEYS:
            value = _configured_text(source.get(key))
            if not value:
                continue
            secrets.update((value, quote(value, safe="", errors="surrogatepass"), repr(value)[1:-1]))
            secrets.add(json.dumps(value)[1:-1])
            if key in ("chat_id", "telegram_api_id"):
                try:
                    secrets.add(str(int(value)))
                except ValueError:
                    pass
        proxy_cfg = source.get("proxy")
        if isinstance(proxy_cfg, dict):
            proxy_pw = _configured_text(proxy_cfg.get("password"))
            if proxy_pw:
                secrets.update((proxy_pw, quote(proxy_pw, safe="", errors="surrogatepass"), repr(proxy_pw)[1:-1]))
                secrets.add(json.dumps(proxy_pw)[1:-1])

    with _secrets_lock:
        if secrets <= _registered_secrets:
            return
        _registered_secrets.update(secrets)
        alternatives = []
        for secret in sorted(_registered_secrets, key=lambda item: (-len(item), item)):
            escaped = re.escape(secret)
            if secret.lstrip("+-").isdigit():
                escaped = rf"(?<!\d){escaped}(?!\d)"
            alternatives.append(escaped)
        _registered_pattern = re.compile("|".join(alternatives))


def redact_log_text(text: str) -> str:
    """Redact configured values and common credential forms before UI or log output."""
    text = _TOKEN_PATTERN.sub(_REDACTED, text)
    text = _LABELED_SECRET_PATTERN.sub(r"\g<label>" + _REDACTED, text)
    pattern = _registered_pattern
    return pattern.sub(_REDACTED, text) if pattern is not None else text


_CAPTION_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")


def render_caption_template(
    template: str,
    *,
    main_folder: str = "",
    subfolder: str = "",
    filename: str = "",
    stem: str = "",
    size_mb: float = 0.0,
    date: str = "",
) -> str:
    """Safely substitute supported caption placeholders without eval or format-string injection."""
    values = {
        "main_folder": str(main_folder),
        "subfolder": str(subfolder),
        "filename": str(filename),
        "stem": str(stem),
        "size_mb": f"{float(size_mb):.1f}",
        "date": str(date),
    }
    return _CAPTION_PLACEHOLDER_RE.sub(
        lambda match: values.get(match.group(1), match.group(0)),
        template,
    )


_SCHEDULE_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_schedule_time(value: Any) -> tuple[int, int]:
    """Parse an 'HH:MM' 24-hour clock string into (hour, minute)."""
    if not isinstance(value, str):
        raise ValueError("schedule time must be an 'HH:MM' string")
    match = _SCHEDULE_TIME_RE.match(value.strip())
    if not match:
        raise ValueError("schedule time must match HH:MM (00:00 to 23:59)")
    return int(match.group(1)), int(match.group(2))


def is_within_schedule(cfg: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    """Return True if uploads are currently allowed by the configured schedule window."""
    if not cfg.get("schedule_enabled", False):
        return True
    try:
        sh, sm = parse_schedule_time(cfg.get("schedule_start", DEFAULT_CONFIG["schedule_start"]))
        eh, em = parse_schedule_time(cfg.get("schedule_end", DEFAULT_CONFIG["schedule_end"]))
    except ValueError:
        return True
    current = now if now is not None else datetime.now()
    now_min = current.hour * 60 + current.minute
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= now_min <= end_min
    return now_min >= start_min or now_min <= end_min


def seconds_until_schedule_start(cfg: Dict[str, Any], now: Optional[datetime] = None) -> float:
    """Return seconds remaining until the next schedule_start when outside the window (0.0 if inside)."""
    current = now if now is not None else datetime.now()
    if is_within_schedule(cfg, current):
        return 0.0
    sh, sm = parse_schedule_time(cfg.get("schedule_start", DEFAULT_CONFIG["schedule_start"]))
    target = current.replace(hour=sh, minute=sm, second=0, microsecond=0)
    if target <= current:
        target += timedelta(days=1)
    return max(0.0, (target - current).total_seconds())


def parse_topic_id(value: Any) -> Optional[int]:
    """Parse an optional Telegram forum topic_id (positive integer or None)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("topic_id cannot be boolean")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        parsed = int(stripped)
    elif isinstance(value, int):
        parsed = value
    else:
        raise ValueError("topic_id must be an integer")
    if parsed <= 0:
        raise ValueError("topic_id must be positive")
    return parsed


def resolve_folder_route(
    cfg: Dict[str, Any],
    folder_or_path: Optional[str | os.PathLike[str]] = None,
) -> tuple[str, Optional[int]]:
    """Resolve effective (chat_id, topic_id) for a folder/file with fallback to global settings."""
    default_chat = str(cfg.get("chat_id", "")).strip()
    try:
        default_topic = parse_topic_id(cfg.get("topic_id"))
    except ValueError:
        default_topic = None
    routes = cfg.get("folder_routes")
    if not folder_or_path or not isinstance(routes, dict) or not routes:
        return default_chat, default_topic

    target_abs = os.path.abspath(os.fspath(folder_or_path))
    target_path = Path(target_abs)
    ancestors = [target_path, *target_path.parents]
    ancestor_norms = [os.path.normcase(str(p)) for p in ancestors]
    ancestor_names = [p.name.casefold() for p in ancestors if p.name]

    matched_route: Optional[Dict[str, Any]] = None
    path_routes: dict[str, Dict[str, Any]] = {}
    name_routes: dict[str, Dict[str, Any]] = {}
    for key, route in routes.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(route, dict):
            continue
        cleaned = key.strip()
        if os.sep in cleaned or "/" in cleaned or (os.altsep and os.altsep in cleaned):
            path_routes[os.path.normcase(os.path.abspath(cleaned))] = route
        else:
            name_routes[cleaned.casefold()] = route

    for norm in ancestor_norms:
        if norm in path_routes:
            matched_route = path_routes[norm]
            break
    if matched_route is None:
        for name in ancestor_names:
            if name in name_routes:
                matched_route = name_routes[name]
                break

    if matched_route is None:
        return default_chat, default_topic

    route_chat = _configured_text(matched_route.get("chat_id")) or default_chat
    if "topic_id" in matched_route:
        try:
            route_topic = parse_topic_id(matched_route.get("topic_id"))
        except ValueError:
            route_topic = default_topic
    else:
        route_topic = default_topic
    return route_chat, route_topic


def _limit_errors(cfg: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    sizes = {}
    for key, number, allow_zero in (
        ("max_file_size_mb", float, False),
        ("target_size_mb", float, False),
        ("upload_workers", int, False),
        ("max_upload_kbps", int, True),
        ("file_stable_checks", int, False),
        ("file_stable_seconds", float, False),
        ("reconciliation_interval_seconds", float, False),
        ("folder_idle_seconds", float, True),
        ("delay_between_uploads", float, True),
    ):
        raw = cfg.get(key, DEFAULT_CONFIG[key])
        try:
            value = number(raw)
            if (
                isinstance(raw, bool)
                or not math.isfinite(value)
                or value < 0
                or (not allow_zero and value == 0)
                or (number is int and isinstance(raw, float) and raw != value)
            ):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            expectation = (
                "a finite non-negative number" if allow_zero
                else "a positive integer" if number is int
                else "a finite positive number"
            )
            errors.append(f"Parameter '{key}' must be {expectation}.")
        else:
            if key in ("max_file_size_mb", "target_size_mb"):
                sizes[key] = value

    if "max_file_size_mb" in sizes and sizes["max_file_size_mb"] > _TELEGRAM_MAX_FILE_MB:
        errors.append(
            f"Parameter 'max_file_size_mb' must not exceed the Telegram limit ({_TELEGRAM_MAX_FILE_MB} MiB)."
        )
    if len(sizes) == 2:
        target = sizes["target_size_mb"]
        maximum = min(sizes["max_file_size_mb"], _TELEGRAM_MAX_FILE_MB)
        if target >= maximum or not 0 < int(target * _MIB) < int(maximum * _MIB):
            errors.append(
                "Parameter 'target_size_mb' must be at least one byte and below "
                f"'max_file_size_mb' and the Telegram limit ({_TELEGRAM_MAX_FILE_MB} MiB)."
            )
    if not isinstance(cfg.get("split_oversize", DEFAULT_CONFIG["split_oversize"]), bool):
        errors.append("Parameter 'split_oversize' must be true or false.")
    if not isinstance(cfg.get("caption_template", DEFAULT_CONFIG["caption_template"]), str):
        errors.append("Parameter 'caption_template' must be a string.")
    if not isinstance(cfg.get("group_photos_as_album", DEFAULT_CONFIG["group_photos_as_album"]), bool):
        errors.append("Parameter 'group_photos_as_album' must be true or false.")
    if not isinstance(cfg.get("schedule_enabled", DEFAULT_CONFIG["schedule_enabled"]), bool):
        errors.append("Parameter 'schedule_enabled' must be true or false.")
    for sched_key in ("schedule_start", "schedule_end"):
        try:
            parse_schedule_time(cfg.get(sched_key, DEFAULT_CONFIG[sched_key]))
        except ValueError:
            errors.append(f"Parameter '{sched_key}' must be a valid 24-hour time in HH:MM format.")
    if normalize_upload_order(cfg.get("upload_order", DEFAULT_CONFIG["upload_order"])) not in UPLOAD_ORDERS:
        errors.append("Parameter 'upload_order' must be 'priority', 'folder', or 'productive'.")
    exclusions = cfg.get("excluded_paths", [])
    if not isinstance(exclusions, list) or any(not isinstance(path, str) or not path for path in exclusions):
        errors.append("Parameter 'excluded_paths' must be a list of nonempty paths.")
    proxy_cfg = cfg.get("proxy", DEFAULT_PROXY)
    if not isinstance(proxy_cfg, dict):
        errors.append("Parameter 'proxy' must be a JSON object.")
    else:
        enabled = proxy_cfg.get("enabled", False)
        if not isinstance(enabled, bool):
            errors.append("Parameter 'proxy.enabled' must be true or false.")
        elif enabled:
            scheme = str(proxy_cfg.get("scheme", "")).strip().lower()
            if scheme not in PROXY_SCHEMES:
                errors.append("Parameter 'proxy.scheme' must be 'socks5' or 'http'.")
            host = str(proxy_cfg.get("host", "")).strip()
            if not host:
                errors.append("Parameter 'proxy.host' is required when proxy is enabled.")
            port = proxy_cfg.get("port")
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                errors.append("Parameter 'proxy.port' must be an integer between 1 and 65535.")
    if "topic_id" in cfg and cfg["topic_id"] not in (None, ""):
        try:
            parse_topic_id(cfg["topic_id"])
        except ValueError:
            errors.append("Parameter 'topic_id' must be a positive integer or null.")
    routes = cfg.get("folder_routes", {})
    if not isinstance(routes, dict):
        errors.append("Parameter 'folder_routes' must be a JSON object mapping folders to routes.")
    else:
        for folder_key, route in routes.items():
            if not isinstance(folder_key, str) or not folder_key.strip() or not isinstance(route, dict):
                errors.append("Parameter 'folder_routes' entries must map nonempty folder keys to route objects.")
                break
            if "chat_id" in route and route["chat_id"] not in (None, "") and not _configured_text(route["chat_id"]):
                errors.append(f"Route '{folder_key}' has an invalid 'chat_id'.")
            if "topic_id" in route and route["topic_id"] not in (None, ""):
                try:
                    parse_topic_id(route["topic_id"])
                except ValueError:
                    errors.append(f"Route '{folder_key}' parameter 'topic_id' must be a positive integer or null.")
    theme = cfg.get("theme", DEFAULT_CONFIG["theme"])
    if not isinstance(theme, str) or theme not in THEMES:
        errors.append("Parameter 'theme' must be 'light', 'dark', or 'dark_oled'.")
    language = cfg.get("language", DEFAULT_CONFIG["language"])
    if not isinstance(language, str) or language not in LANGUAGES:
        errors.append("Parameter 'language' must be 'pt_BR' or 'en'.")
    return errors


def validate_config(cfg: Dict[str, Any]) -> List[str]:
    """
    Validates configuration values.
    Returns a list of error descriptions (empty list means valid).
    """
    effective = _apply_env_overrides(cfg, strict=False)
    errors: List[str] = []
    for key in _CREDENTIAL_KEYS:
        value = _configured_text(effective.get(key))
        if not value:
            errors.append(f"Required parameter not configured: '{key}'")
        elif key == "telegram_api_id":
            try:
                if int(value) <= 0:
                    raise ValueError
            except ValueError:
                errors.append("Parameter 'telegram_api_id' must be a positive integer.")

    if not _watch_paths(effective):
        errors.append("Required parameter not configured: 'watch_folder' or 'watch_folders'")

    return errors + _limit_errors(effective)


def load_config(path: str | os.PathLike[str] = "config.json", create_default_if_missing: bool = True) -> Dict[str, Any]:
    """Load a JSON object, applying defaults and optional env overrides without requiring credentials on first launch."""
    display_path = redact_log_text(os.fsdecode(path))
    merged = deepcopy(DEFAULT_CONFIG)
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            cfg = json.load(stream)
    except FileNotFoundError:
        if create_default_if_missing:
            save_config(merged, path)
        merged = _apply_env_overrides(merged, strict=True)
        register_log_secrets(merged)
        return merged
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"Invalid JSON in configuration '{display_path}' at line {exc.lineno}, column {exc.colno}."
        ) from None
    except UnicodeError:
        raise ConfigError(f"Configuration '{display_path}' must be UTF-8 encoded.") from None
    except (ValueError, RecursionError):
        raise ConfigError(f"JSON numbers or nesting in configuration '{display_path}' are too large.") from None
    except OSError as exc:
        raise ConfigError(f"Cannot read configuration '{display_path}': {_file_error_reason(exc)}.") from None

    if not isinstance(cfg, dict):
        raise ConfigError(f"Configuration '{display_path}' must contain a JSON object.")
    _harden_config_permissions(os.fspath(path))
    merged.update(cfg)
    if isinstance(cfg.get("proxy"), dict):
        merged["proxy"] = {**DEFAULT_PROXY, **cfg["proxy"]}
    merged = _apply_env_overrides(merged, strict=True)
    register_log_secrets(merged)
    errors = _limit_errors(merged)
    if errors:
        raise ConfigError(f"Invalid settings in configuration '{redact_log_text(display_path)}': {' '.join(errors)}")
    merged["upload_order"] = normalize_upload_order(merged["upload_order"])
    return merged


def _strip_env_injected_credentials(cfg: Dict[str, Any], destination: str) -> Dict[str, Any]:
    env_vals = _env_credentials()
    if not env_vals:
        return cfg
    on_disk: Dict[str, Any] = {}
    if os.path.isfile(destination):
        try:
            with open(destination, "r", encoding="utf-8-sig") as stream:
                loaded = json.load(stream)
                if isinstance(loaded, dict):
                    on_disk = loaded
        except (OSError, ValueError):
            on_disk = {}
    sanitized = dict(cfg)
    for key, env_value in env_vals.items():
        if str(sanitized.get(key, "")).strip() == env_value:
            disk_value = _configured_text(on_disk.get(key))
            if disk_value != env_value:
                sanitized[key] = on_disk.get(key, "")
    return sanitized


def save_config(cfg: Dict[str, Any], path: str | os.PathLike[str] = "config.json") -> None:
    """Atomically replace the configuration after writing a private sibling file."""
    if not isinstance(cfg, dict):
        raise ConfigError("Configuration settings must be a JSON object.")
    register_log_secrets(cfg)
    destination = os.path.abspath(os.fsdecode(path))
    display_path = redact_log_text(os.fsdecode(path))
    to_persist = _strip_env_injected_credentials(cfg, destination)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", errors="backslashreplace", newline="\n", delete=False,
            dir=os.path.dirname(destination), prefix=".tgupsend-config-", suffix=".tmp",
        ) as stream:
            temporary_path = stream.name
            if os.name == "posix":
                os.chmod(temporary_path, 0o600)
            json.dump(to_persist, stream, indent=4, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, destination)
        temporary_path = None
        if os.name == "posix":
            os.chmod(destination, 0o600)
    except (TypeError, ValueError, RecursionError):
        raise ConfigError(f"Cannot save configuration '{display_path}': settings must be valid JSON.") from None
    except OSError as exc:
        raise ConfigError(f"Cannot save configuration '{display_path}': {_file_error_reason(exc)}.") from None
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass


def _file_error_reason(exc: OSError) -> str:
    return os.strerror(exc.errno) if exc.errno is not None else type(exc).__name__


_LOG_MAX_BYTES = 5 * _MIB
_LOG_BACKUP_COUNT = 3
_logging_lock = Lock()
_LOG_CONTEXT_FIELDS = (
    "operation_id", "operation", "event", "job_id", "state", "previous_state", "status",
    "path", "filename", "folder", "attempt", "attempts", "next_attempt", "retry_after",
    "encoder", "error", "reason", "bytes", "size_bytes", "sent_bytes", "total_bytes",
    "input_bytes", "output_bytes", "max_bytes", "duration", "duration_ms", "duration_seconds",
)


def read_operation_logs(path: str, operation_id: str) -> list[str]:
    """Find exact correlated entries, including retained rotations."""
    latest = deque(maxlen=200)
    for index in range(_LOG_BACKUP_COUNT, -1, -1):
        try:
            with open(f"{path}.{index}" if index else path, encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    if operation_id not in line:
                        continue
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(entry, dict) and entry.get("operation_id") == operation_id:
                        latest.append(redact_log_text(line.rstrip()))
        except OSError:
            continue
    return list(latest)


class _JSONLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": redact_log_text(record.name),
            "message": redact_log_text(record.getMessage()),
        }
        if operation_id := operation_context.get():
            entry["operation_id"] = operation_id
        for key in _LOG_CONTEXT_FIELDS:
            if key not in record.__dict__:
                continue
            value = record.__dict__[key]
            if isinstance(value, str):
                entry[key] = redact_log_text(value)
            elif type(value) in (int, float) and (type(value) is int or math.isfinite(value)):
                pattern = _registered_pattern
                entry[key] = _REDACTED if pattern is not None and pattern.fullmatch(str(value)) else value
            elif value is None or type(value) is bool:
                entry[key] = value
        if record.exc_info:
            entry["exception"] = redact_log_text(self.formatException(record.exc_info))
        if record.stack_info:
            entry["stack"] = redact_log_text(self.formatStack(record.stack_info))
        return json.dumps(entry, separators=(",", ":"), allow_nan=False)


class _HumanLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_log_text(super().format(record))


_HUMAN_LOG_FORMATTER = _HumanLogFormatter(
    "[%(asctime)s] %(levelname)-8s %(message)s", datefmt="%Y-%m-%d %H:%M:%S",
)


class _PrivateLogErrors:
    def handleError(self, record: logging.LogRecord) -> None:
        # logging.Handler.handleError prints the unsanitized message and args.
        if logging.raiseExceptions and sys.stderr is not None:
            try:
                sys.stderr.write("tgupsend: could not write a log record.\n")
            except (OSError, ValueError):
                pass


class _ConsoleLogHandler(_PrivateLogErrors, logging.StreamHandler):
    pass


class _FileLogHandler(_PrivateLogErrors, RotatingFileHandler):
    def _open(self):
        def private_opener(path: str, flags: int) -> int:
            return os.open(path, flags, 0o600)

        return self._builtin_open(
            self.baseFilename, self.mode, encoding=self.encoding, errors=self.errors, opener=private_opener,
        )

    def emit(self, record: logging.LogRecord) -> None:
        if not self._closed:
            super().emit(record)


def _is_legacy_log(path: str) -> bool:
    try:
        with open(path, "rb") as stream:
            return stream.read(1) == b"["  # The previous formatter starts each line with [local time].
    except (FileNotFoundError, PermissionError):
        return False


class EventEmitterLogHandler(_PrivateLogErrors, logging.Handler):
    """Bridges standard logging records into the EventEmitter."""

    def __init__(self, emitter: EventEmitter):
        super().__init__()
        self.emitter = emitter
        self.setFormatter(_HUMAN_LOG_FORMATTER)

    def emit(self, record: logging.LogRecord) -> None:
        if self._closed:
            return
        try:
            msg = self.format(record)
            self.emitter.emit(
                EventType.LOG,
                level=record.levelname,
                message=msg,
                created=record.created,
            )
        except Exception:
            self.handleError(record)


def setup_logging(
    log_file: str | os.PathLike[str] = "uploader.log",
    emitter: Optional[EventEmitter] = None,
    level: int = logging.DEBUG,
    *,
    config: Optional[Dict[str, Any]] = None,
) -> logging.Logger:
    """Configure one rotating JSON file, a human console, and an optional current UI sink."""
    if config is not None:
        register_log_secrets(config)
    logger = logging.getLogger("TelegramUploader")
    path = os.path.abspath(log_file)

    with _logging_lock:
        logger.setLevel(level)
        logger.propagate = False
        current_file = next((h for h in logger.handlers if isinstance(h, _FileLogHandler)), None)
        if current_file is None or os.path.normcase(current_file.baseFilename) != os.path.normcase(path):
            legacy = _is_legacy_log(path)
            file_handler = _FileLogHandler(
                path, maxBytes=_LOG_MAX_BYTES, backupCount=_LOG_BACKUP_COUNT, encoding="utf-8",
            )
            try:
                if legacy:
                    file_handler.doRollover()
            except OSError:
                file_handler.close()
                raise
            file_handler.setFormatter(_JSONLogFormatter())
            file_handler.setLevel(logging.DEBUG)
            if current_file is not None:
                logger.removeHandler(current_file)
                current_file.close()
            logger.addHandler(file_handler)

        if sys.stderr is not None and not any(isinstance(h, _ConsoleLogHandler) for h in logger.handlers):
            console = _ConsoleLogHandler()
            console.setLevel(logging.INFO)
            console.setFormatter(_HUMAN_LOG_FORMATTER)
            logger.addHandler(console)

        current_ui = next((h for h in logger.handlers if isinstance(h, EventEmitterLogHandler)), None)
        if current_ui is not None and current_ui.emitter is not emitter:
            logger.removeHandler(current_ui)
            current_ui.close()
            current_ui = None
        if emitter is not None and current_ui is None:
            ui = EventEmitterLogHandler(emitter)
            ui.setLevel(logging.INFO)
            logger.addHandler(ui)

    return logger


def close_logging(*, emitter: Optional[EventEmitter] = None) -> None:
    """Release the profile file and UI bridge, retaining the redacting console."""
    logger = logging.getLogger("TelegramUploader")
    with _logging_lock:
        if emitter is not None and not any(
            isinstance(handler, EventEmitterLogHandler) and handler.emitter is emitter for handler in logger.handlers
        ):
            return
        for handler in tuple(logger.handlers):
            if isinstance(handler, (_FileLogHandler, EventEmitterLogHandler)):
                logger.removeHandler(handler)
                handler.close()
