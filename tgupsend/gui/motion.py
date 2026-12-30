"""Purposeful, reduced-motion-aware motion primitives for TGUpSend's Qt interface."""

from __future__ import annotations

import os
from typing import Callable, Optional, Sequence

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractButton, QApplication, QGraphicsOpacityEffect, QLabel, QProgressBar, QWidget

FAST_MS = 140
STANDARD_MS = 180
SPINNER_STEP_MS = 33
SPINNER_ANGLE_STEP = 15

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}
_reduced_motion_override: Optional[bool] = None


def set_reduced_motion_override(enabled: Optional[bool]) -> None:
    """Explicitly force reduced motion on/off (pass None to restore automatic detection)."""
    global _reduced_motion_override
    _reduced_motion_override = enabled


def prefers_reduced_motion() -> bool:
    """Return True when reduced motion is requested via override, env var, or system hints."""
    if _reduced_motion_override is not None:
        return _reduced_motion_override
    env = os.environ.get("TGUPSEND_REDUCED_MOTION")
    if env is not None:
        normalized = env.strip().lower()
        if normalized in _TRUTHY:
            return True
        if normalized in _FALSY:
            return False
    app = QApplication.instance()
    if app is not None:
        hints = app.styleHints()
        if hints is not None:
            checker = getattr(hints, "prefersReducedMotion", None)
            if callable(checker):
                try:
                    return bool(checker())
                except Exception:
                    return False
    return False


def rotated_pixmap(base: QPixmap, angle: float) -> QPixmap:
    """Return a center-rotated copy of *base* preserving its exact size and DPR."""
    if base.isNull():
        return QPixmap()
    size = base.size()
    dpr = base.devicePixelRatio() or 1.0
    canvas = QPixmap(size)
    canvas.setDevicePixelRatio(dpr)
    canvas.fill(Qt.GlobalColor.transparent)
    logical_w = size.width() / dpr
    logical_h = size.height() / dpr
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.translate(logical_w / 2.0, logical_h / 2.0)
    painter.rotate(angle)
    painter.translate(-logical_w / 2.0, -logical_h / 2.0)
    painter.drawPixmap(0, 0, base)
    painter.end()
    return canvas


class RotatingIconController(QObject):
    """Smoothly rotate a vector icon across one or more buttons/labels with reduced-motion fallback."""

    def __init__(
        self,
        targets: Sequence[QWidget],
        icon_factory: Callable[[], QIcon],
        *,
        size: int = 16,
        step_ms: int = SPINNER_STEP_MS,
        angle_step: int = SPINNER_ANGLE_STEP,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self._targets = tuple(targets)
        self._icon_factory = icon_factory
        self._size = max(12, int(size))
        self._angle_step = max(1, int(angle_step))
        self._running = False
        self._reduced = False
        self._angle = 0
        self._frame_count = 0
        self._base_pixmap = QPixmap()
        self._timer = QTimer(self)
        self._timer.setInterval(max(16, int(step_ms)))
        self._timer.timeout.connect(self.tick)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def angle(self) -> int:
        return self._angle

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def reduced_motion_active(self) -> bool:
        return self._reduced

    def start(self) -> None:
        self._timer.stop()
        self._running = True
        self._angle = 0
        self._frame_count = 0
        self._reduced = prefers_reduced_motion()
        base_icon = self._icon_factory()
        self._base_pixmap = base_icon.pixmap(QSize(self._size, self._size))
        self._apply_pixmap(self._base_pixmap)
        if not self._reduced:
            self._timer.start()

    def tick(self) -> None:
        if not self._running or self._reduced:
            self._timer.stop()
            return
        self._angle = (self._angle + self._angle_step) % 360
        self._frame_count += 1
        self._apply_pixmap(rotated_pixmap(self._base_pixmap, self._angle))

    def stop(self) -> None:
        self._timer.stop()
        self._running = False
        self._reduced = False
        self._angle = 0
        base_icon = self._icon_factory()
        base_pm = base_icon.pixmap(QSize(self._size, self._size))
        for target in self._targets:
            if isinstance(target, QAbstractButton):
                target.setIcon(base_icon)
            elif isinstance(target, QLabel):
                target.setPixmap(base_pm)

    def _apply_pixmap(self, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        rotated = QIcon()
        rotated.addPixmap(pixmap, QIcon.Mode.Normal)
        rotated.addPixmap(pixmap, QIcon.Mode.Disabled)
        for target in self._targets:
            if isinstance(target, QAbstractButton):
                target.setIcon(rotated)
            elif isinstance(target, QLabel):
                target.setPixmap(pixmap)


class ProgressAnimator(QObject):
    """Smooth ease-out progress bar updates with instant snap on reset or reduced motion."""

    def __init__(
        self,
        bar: QProgressBar,
        *,
        duration_ms: int = STANDARD_MS,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent or bar)
        self._bar = bar
        self._duration_ms = max(0, int(duration_ms))
        self._animation = QPropertyAnimation(bar, b"value", self)
        self._animation.setDuration(self._duration_ms)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def set_value(self, value: int) -> None:
        target = max(self._bar.minimum(), min(self._bar.maximum(), int(value)))
        current = self._bar.value()
        self._animation.stop()
        if (
            self._duration_ms <= 0
            or prefers_reduced_motion()
            or target <= self._bar.minimum()
            or target <= current
            or not self._bar.isVisible()
        ):
            self._bar.setValue(target)
            return
        self._animation.setStartValue(current)
        self._animation.setEndValue(target)
        self._animation.start()

    def stop(self) -> None:
        self._animation.stop()


def fade_in_widget(widget: QWidget, duration_ms: int = FAST_MS) -> Optional[QPropertyAnimation]:
    """Subtly reveal *widget* with an ease-out opacity transition, clearing the effect on finish."""
    widget.show()
    if duration_ms <= 0 or prefers_reduced_motion() or not widget.isVisible():
        if widget.graphicsEffect() is not None:
            widget.setGraphicsEffect(None)
        return None
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration_ms)
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _cleanup() -> None:
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)

    animation.finished.connect(_cleanup)
    widget._fade_animation = animation  # type: ignore[attr-defined]
    animation.start()
    return animation
