"""
Core event system for tgupsend.
Provides a thread-safe publish/subscribe bus for decoupling engine execution from UI/CLI.
"""

from __future__ import annotations

import time
import logging
from dataclasses import dataclass, field
from enum import Enum
from threading import Lock
from typing import Callable, Dict, List, Optional, Any


class EventType(str, Enum):
    # Lifecycle & status
    STATUS_CHANGED = "status_changed"
    ERROR = "error"
    LOG = "log"

    # Directory scan
    SCAN_STARTED = "scan_started"
    SCAN_PROGRESS = "scan_progress"
    SCAN_FINISHED = "scan_finished"

    # Folder batching
    FOLDER_STARTED = "folder_started"
    FOLDER_FINISHED = "folder_finished"
    FOLDER_STATUS = "folder_status"
    JOB_CHANGED = "job_changed"
    QUEUE_STATUS = "queue_status"

    # File lifecycle
    FILE_DETECTED = "file_detected"
    FILE_CHECKING = "file_checking"
    FILE_STABLE = "file_stable"
    FILE_SKIPPED = "file_skipped"

    # Compression
    COMPRESSION_STARTED = "compression_started"
    COMPRESSION_PROGRESS = "compression_progress"
    COMPRESSION_FINISHED = "compression_finished"

    # Upload
    UPLOAD_STARTED = "upload_started"
    UPLOAD_PROGRESS = "upload_progress"
    UPLOAD_FINISHED = "upload_finished"
    UPLOAD_FAILED = "upload_failed"
    FLOOD_WAIT = "flood_wait"


@dataclass
class Event:
    type: EventType
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


class EventEmitter:
    """Thread-safe event dispatcher."""

    def __init__(self):
        self._lock = Lock()
        self._subscribers: Dict[Optional[EventType], List[Callable[[Event], None]]] = {}

    def subscribe(self, callback: Callable[[Event], None], event_type: Optional[EventType] = None) -> None:
        """Subscribe to a specific event type, or None for all events."""
        with self._lock:
            if event_type not in self._subscribers:
                self._subscribers[event_type] = []
            if callback not in self._subscribers[event_type]:
                self._subscribers[event_type].append(callback)

    def unsubscribe(self, callback: Callable[[Event], None], event_type: Optional[EventType] = None) -> None:
        """Unsubscribe a callback."""
        with self._lock:
            if event_type in self._subscribers and callback in self._subscribers[event_type]:
                self._subscribers[event_type].remove(callback)

    def emit(self, event_type: EventType, **data: Any) -> None:
        """Dispatch an event to all registered listeners."""
        event = Event(type=event_type, data=data)
        callbacks_to_call: List[Callable[[Event], None]] = []

        with self._lock:
            # Type-specific listeners
            if event_type in self._subscribers:
                callbacks_to_call.extend(self._subscribers[event_type])
            # Wildcard listeners (listening to all events)
            if None in self._subscribers:
                callbacks_to_call.extend(self._subscribers[None])

        for cb in callbacks_to_call:
            try:
                cb(event)
            except Exception as e:
                logging.getLogger("TelegramUploader").debug(f"Error in event callback: {e}")

    def clear(self) -> None:
        with self._lock:
            self._subscribers.clear()
