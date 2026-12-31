"""iOS Craft (Apple HIG) native Qt presentation tokens and controls for tgupsend."""

from functools import lru_cache
from string import Template

from PySide6.QtCore import Property, QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QIconEngine, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QSizePolicy

from tgupsend.gui.motion import STANDARD_MS, prefers_reduced_motion

PRIMARY, GREEN, AMBER, CORAL, MUTED, OUTLINE = "primary", "green", "amber", "coral", "muted", "outline"
_TONES = (PRIMARY, GREEN, AMBER, CORAL, MUTED, OUTLINE)

_DARK = dict(
    canvas="#0E0E10",
    surface="#1C1C1E",
    inset="#2C2C2E",
    raised="#242426",
    control="#2C2C2E",
    hover="#3A3A3C",
    badge="#2C2C2E",
    divider="rgba(84, 84, 88, 0.42)",
    divider_hex="#38383A",
    grid="rgba(84, 84, 88, 0.26)",
    grid_hex="#2C2C2E",
    text="#FFFFFF",
    muted="#AEAEB2",
    outline="#8E8E93",
    primary="#0A84FF",
    accent="#409CFF",
    green="#30D158",
    encode="#30D158",
    amber="#FF9F0A",
    coral="#FF453A",
    on_primary="#FFFFFF",
    selection="rgba(10, 132, 255, 0.22)",
    selection_hex="#1A3A5C",
    brand="rgba(10, 132, 255, 0.18)",
    brand_border="rgba(10, 132, 255, 0.30)",
    green_tint="rgba(48, 209, 88, 0.18)",
    amber_tint="rgba(255, 159, 10, 0.18)",
    danger="rgba(255, 69, 58, 0.18)",
    danger_hover="rgba(255, 69, 58, 0.28)",
    segment_track="#1C1C1E",
    segment_active="#323236",
    card_border="rgba(255, 255, 255, 0.05)",
)

_COLORS = {
    "dark": _DARK,
    "dark_oled": _DARK | dict(
        canvas="#000000",
        surface="#141416",
        inset="#1C1C1E",
        raised="#1C1C1E",
        control="#222226",
        hover="#2E2E33",
        badge="#1C1C1E",
        divider="rgba(255, 255, 255, 0.10)",
        divider_hex="#262629",
        grid="rgba(255, 255, 255, 0.06)",
        grid_hex="#1C1C1E",
        segment_track="#141416",
        segment_active="#28282C",
        card_border="rgba(255, 255, 255, 0.09)",
    ),
    "light": dict(
        canvas="#F2F2F7",
        surface="#FFFFFF",
        inset="#E9E9EE",
        raised="#F5F5F8",
        control="#E5E5EA",
        hover="#D8D8DF",
        badge="#E5E5EA",
        divider="rgba(60, 60, 67, 0.12)",
        divider_hex="#D1D1D6",
        grid="rgba(60, 60, 67, 0.08)",
        grid_hex="#E5E5EA",
        text="#000000",
        muted="#6C6C70",
        outline="#8E8E93",
        primary="#007AFF",
        accent="#0066D6",
        green="#34C759",
        encode="#28B84D",
        amber="#FF9500",
        coral="#FF3B30",
        on_primary="#FFFFFF",
        selection="rgba(0, 122, 255, 0.14)",
        selection_hex="#D6E9FF",
        brand="rgba(0, 122, 255, 0.12)",
        brand_border="rgba(0, 122, 255, 0.24)",
        green_tint="rgba(52, 199, 89, 0.14)",
        amber_tint="rgba(255, 149, 0, 0.14)",
        danger="rgba(255, 59, 48, 0.13)",
        danger_hover="rgba(255, 59, 48, 0.22)",
        segment_track="#E5E5EA",
        segment_active="#FFFFFF",
        card_border="transparent",
    ),
}


def theme_color(role):
    app = QApplication.instance()
    theme = app.property("studioTheme") if app is not None else "dark"
    return QColor(_COLORS[theme or "dark"][role])


def set_dynamic_property(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()


def set_tone(label, role):
    set_dynamic_property(label, "tone", role)


class ElidedLabel(QLabel):
    """Keep long filenames and watch paths from widening the window."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full_text = ""
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def text(self):
        return self._full_text

    def setText(self, text: str) -> None:
        if text == self._full_text:
            return
        self._full_text = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._elide()

    def _elide(self):
        super().setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideMiddle, self.contentsRect().width()))


class _StudioIcon(QIconEngine):
    def __init__(self, kind, role):
        super().__init__()
        self.kind, self.role = kind, role

    def clone(self):
        return _StudioIcon(self.kind, self.role)

    def paint(self, painter, rect, mode, state):
        role = OUTLINE if mode == QIcon.Mode.Disabled else self.role
        painter.drawPixmap(rect, _icon_pixmap(self.kind, theme_color(role).name()))

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, pixmap.rect(), mode, state)
        painter.end()
        return pixmap


def icon(kind, color=PRIMARY):
    return QIcon(_StudioIcon(kind, color))


class IconLabel(QLabel):
    """Paint the current theme's icon instead of retaining a colored pixmap."""

    def __init__(self, kind, color=PRIMARY, size=18):
        super().__init__()
        self._icon = icon(kind, color)
        self._size = size
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        super().paintEvent(event)
        rect = QRect(0, 0, self._size, self._size)
        rect.moveCenter(self.rect().center())
        painter = QPainter(self)
        self._icon.paint(painter, rect)
        painter.end()


class SquircleIconBadge(QFrame):
    """iOS-style tinted squircle icon badge (36x36 default, 10px radius)."""

    def __init__(self, kind: str, role: str = PRIMARY, *, box_size: int = 36, icon_size: int = 18, parent=None):
        super().__init__(parent)
        self.setObjectName("studioIconBadge")
        self.setFixedSize(box_size, box_size)
        set_tone(self, role)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignCenter)
        layout.addWidget(IconLabel(kind, role, icon_size))


class IOSToggleSwitch(QCheckBox):
    """Apple HIG pill toggle switch, drop-in compatible with QCheckBox."""

    _TRACK_W = 44
    _TRACK_H = 26
    _THUMB_D = 22
    _MARGIN = 2
    _GAP = 10

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._thumb_pos = 1.0 if self.isChecked() else 0.0
        self._anim = QPropertyAnimation(self, b"thumb_position", self)
        self._anim.setDuration(STANDARD_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate_to_state)

    def _get_thumb_pos(self) -> float:
        return self._thumb_pos

    def _set_thumb_pos(self, value: float) -> None:
        clamped = max(0.0, min(1.0, float(value)))
        if clamped != self._thumb_pos:
            self._thumb_pos = clamped
            self.update()

    thumb_position = Property(float, _get_thumb_pos, _set_thumb_pos)

    def _animate_to_state(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        self._anim.stop()
        if prefers_reduced_motion() or not self.isVisible():
            self._set_thumb_pos(target)
            return
        self._anim.setStartValue(self._thumb_pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self.text()) if self.text() else 0
        width = self._TRACK_W + (self._GAP + text_w + 4 if text_w else 0)
        height = max(self._TRACK_H + 4, fm.height() + 4)
        return QSize(width, height)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        y = (self.height() - self._TRACK_H) / 2.0
        track_rect = QRectF(0.0, y, float(self._TRACK_W), float(self._TRACK_H))

        off_color = theme_color("control")
        on_color = theme_color(GREEN)
        t = self._thumb_pos
        track_color = QColor(
            round(off_color.red() + (on_color.red() - off_color.red()) * t),
            round(off_color.green() + (on_color.green() - off_color.green()) * t),
            round(off_color.blue() + (on_color.blue() - off_color.blue()) * t),
        )
        if not self.isEnabled():
            track_color.setAlphaF(0.45)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        radius = self._TRACK_H / 2.0
        painter.drawRoundedRect(track_rect, radius, radius)

        if self.hasFocus():
            focus_pen = QPen(theme_color(PRIMARY), 1.5)
            painter.setPen(focus_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track_rect.adjusted(0.75, 0.75, -0.75, -0.75), radius, radius)

        travel = self._TRACK_W - self._THUMB_D - 2 * self._MARGIN
        thumb_x = self._MARGIN + travel * t
        thumb_y = y + self._MARGIN
        thumb_rect = QRectF(thumb_x, thumb_y, float(self._THUMB_D), float(self._THUMB_D))
        thumb_color = QColor("#FFFFFF")
        if not self.isEnabled():
            thumb_color.setAlphaF(0.8)
        painter.setPen(QPen(QColor(0, 0, 0, 24), 1.0))
        painter.setBrush(thumb_color)
        painter.drawEllipse(thumb_rect)

        label = self.text()
        if label:
            text_color = theme_color("text") if self.isEnabled() else theme_color(OUTLINE)
            painter.setPen(text_color)
            painter.setFont(self.font())
            text_rect = QRectF(
                float(self._TRACK_W + self._GAP),
                0.0,
                max(0.0, float(self.width() - self._TRACK_W - self._GAP)),
                float(self.height()),
            )
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

        painter.end()


@lru_cache(maxsize=128)
def _icon_pixmap(kind, color):
    lines = {
        "send": [[(3, 3), (17, 10), (3, 17), (6, 10), (3, 3)], [(6, 10), (17, 10)]],
        "upload": [[(3, 13), (2, 10), (4, 7), (7, 7), (9, 4), (13, 4), (16, 7), (18, 9), (18, 13), (15, 15), (13, 15)], [(6, 15), (4, 15), (3, 13)], [(10, 17), (10, 9)], [(7, 12), (10, 9), (13, 12)]],
        "movie": [[(3, 5), (17, 5), (17, 16), (3, 16), (3, 5)], [(3, 8), (17, 8)], [(6, 5), (8, 8)], [(11, 5), (13, 8)]],
        "folder": [[(2, 16), (2, 5), (7, 5), (9, 7), (17, 7), (17, 9)], [(2, 16), (5, 9), (19, 9), (16, 16), (2, 16)]],
        "queue": [[(4, 5), (17, 5)], [(4, 10), (17, 10)], [(4, 15), (17, 15)]],
        "logs": [[(2, 4), (18, 4), (18, 16), (2, 16), (2, 4)], [(5, 7), (8, 10), (5, 13)], [(10, 13), (15, 13)]],
        "settings": [[(8, 2), (12, 2), (13, 5), (16, 5), (18, 8), (16, 10), (18, 12), (16, 15), (13, 15), (12, 18), (8, 18), (7, 15), (4, 15), (2, 12), (4, 10), (2, 8), (4, 5), (7, 5), (8, 2)]],
        "history": [[(3, 9), (3, 4), (3, 9), (7, 9)], [(4, 6), (8, 3), (13, 3), (17, 7), (17, 13), (13, 17), (7, 17), (4, 14)], [(10, 6), (10, 10), (13, 12)]],
        "info": [[(10, 8), (10, 14)], [(10, 5), (10, 5.2)]],
        "check": [[(5, 10), (8, 13), (15, 7)]],
        "refresh": [[(13.5, 4.2), (16.8, 4.4), (16.4, 7.8)]],
        "play": [[(6.5, 4.5), (15.8, 10), (6.5, 15.5), (6.5, 4.5)]],
        "pause": [[(6.5, 4.5), (6.5, 15.5)], [(13.5, 4.5), (13.5, 15.5)]],
        "stop": [[(5.5, 5.5), (14.5, 5.5), (14.5, 14.5), (5.5, 14.5), (5.5, 5.5)]],
        "alert": [[(10, 3.2), (17.2, 16), (2.8, 16), (10, 3.2)], [(10, 7.8), (10, 11.4)], [(10, 13.8), (10, 14)]],
    }[kind]
    pix = QPixmap(40, 40)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    stroke_width = 1.8 if kind == "pause" else 1.5
    painter.setPen(QPen(QColor(color), stroke_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if kind in {"info", "check"}:
        painter.drawEllipse(2, 2, 16, 16)
    if kind == "settings":
        painter.drawEllipse(7, 7, 6, 6)
    if kind == "refresh":
        painter.drawArc(QRectF(3.5, 3.5, 13.0, 13.0), 40 * 16, 285 * 16)
    for line in lines:
        for a, b in zip(line, line[1:]):
            painter.drawLine(QPointF(*a), QPointF(*b))
    painter.end()
    return pix


def ui_font(size=12):
    """Scale a Studio size relative to the platform's normal body font (13)."""
    font = QApplication.font()
    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * size / 13)
    else:
        font.setPixelSize(max(1, round(font.pixelSize() * size / 13)))
    return font


def ui_mono_font(size=11):
    """Return a platform monospace font scaled to the Studio type scale."""
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    base = ui_font(size)
    if base.pointSizeF() > 0:
        font.setPointSizeF(base.pointSizeF())
    else:
        font.setPixelSize(base.pixelSize())
    return font


def _font_size(size):
    font = ui_font(size)
    return f"{font.pointSizeF():.3f}pt" if font.pointSizeF() > 0 else f"{font.pixelSize()}px"


def apply_theme(app, theme="dark"):
    if app.property("studioTheme") == theme:
        return
    if app.property("studioTheme") is None:
        app.setStyle("Fusion")
    colors = _COLORS[theme]
    app.setProperty("studioTheme", theme)
    palette = app.style().standardPalette()
    for role, token in (
        (QPalette.Window, "canvas"), (QPalette.WindowText, "text"),
        (QPalette.Base, "inset"), (QPalette.AlternateBase, "raised"),
        (QPalette.Text, "text"), (QPalette.Button, "control"), (QPalette.ButtonText, "text"),
        (QPalette.PlaceholderText, "outline"), (QPalette.Highlight, "selection_hex"),
        (QPalette.HighlightedText, "text"), (QPalette.ToolTipBase, "control"),
        (QPalette.ToolTipText, "text"), (QPalette.Link, PRIMARY),
        (QPalette.Light, "hover"), (QPalette.Midlight, "control"), (QPalette.Mid, "divider_hex"),
        (QPalette.Dark, "grid_hex"), (QPalette.Shadow, "canvas"),
        (QPalette.BrightText, "coral"),
    ):
        palette.setColor(role, QColor(colors[token]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(colors["outline"]))
    app.setPalette(palette)

    tint_map = {
        PRIMARY: colors["brand"],
        GREEN: colors["green_tint"],
        AMBER: colors["amber_tint"],
        CORAL: colors["danger"],
        MUTED: colors["control"],
        OUTLINE: colors["control"],
    }
    tones = "\n".join(
        f'QLabel[tone="{tone}"], QLabel#studioMuted[tone="{tone}"] {{ color: {colors[tone]}; }}'
        f'QLabel#studioStatus[tone="{tone}"] {{ color: {colors[tone]}; background: {tint_map[tone]}; border: none; }}'
        f'QLabel#studioNavBadge[tone="{tone}"] {{ color: {colors[tone]}; background: {tint_map[tone]}; }}'
        f'QFrame#studioIconBadge[tone="{tone}"] {{ background: {tint_map[tone]}; }}'
        f'QFrame#studioRescanBanner[tone="{tone}"] {{ background: {tint_map[tone]}; }}'
        for tone in _TONES
    )
    app.setStyleSheet(_STYLES.substitute(colors) + tones + f"""
QLabel#studioBrand {{ font-size: {_font_size(17)}; }}
QLabel#studioHeading, QLabel#studioPageTitle {{ font-size: {_font_size(22)}; font-weight: 700; }}
QLabel#studioTitle {{ font-size: {_font_size(14)}; }}
QLabel#studioMetricHero {{ font-size: {_font_size(20)}; font-weight: 700; }}
QLabel#studioMuted {{ font-size: {_font_size(12)}; }}
QLabel#studioLabel, QLabel#studioSectionHeader, QHeaderView::section {{ font-size: {_font_size(11)}; }}
QLabel#studioNewBadge, QLabel#studioNavBadge {{ font-size: {_font_size(10)}; }}
""")


_STYLES = Template("""
QMainWindow, QWidget#studioCanvas { background: $canvas; }
QDialog { background: $canvas; }
QFrame#studioHeader, QStatusBar { background: $surface; }
QFrame#studioHeader { border-bottom: 1px solid $divider; }
QFrame#studioSidebar { background: $surface; border-right: 1px solid $divider; }
QFrame#studioPageHeader { background: transparent; border: none; }
QPushButton#studioNavItem { background: transparent; color: $text; border: none; border-radius: 10px; padding: 8px 10px; text-align: left; font-weight: 500; }
QPushButton#studioNavItem:hover { background: $raised; }
QPushButton#studioNavItem[active="true"] { background: $brand; color: $primary; font-weight: 600; }
QPushButton#studioSidebarAction { background: transparent; color: $muted; border: none; border-radius: 10px; padding: 7px 10px; text-align: left; font-weight: 500; }
QPushButton#studioSidebarAction:hover { background: $raised; color: $text; }
QPushButton#studioSidebarAction:disabled { background: transparent; color: $outline; }
QLabel#studioNavBadge { background: $control; color: $muted; border: none; border-radius: 9px; padding: 1px 7px; font-weight: 600; }
QStatusBar { border-top: 1px solid $divider; padding: 5px 18px; }
QStatusBar::item { border: none; }
#studioCard { background: $surface; border: 1px solid $card_border; border-radius: 16px; }
#studioCard[newFolder="true"] { border: 1.5px solid $green; }
QFrame#studioRescanBanner { background: $surface; border: none; border-radius: 14px; }
QFrame#studioRescanBanner QLabel { background: transparent; border: none; }
QFrame#studioIconBadge { background: $control; border: none; border-radius: 10px; }
QFrame#studioIconBadge QLabel { background: transparent; border: none; }
#studioInset { background: $inset; border: none; border-radius: 12px; }
#studioCard QLabel, #studioInset QLabel { background: transparent; border: none; }
#studioCard QLabel#studioNewBadge, QLabel#studioNewBadge { background: $green_tint; color: $green; border: none; border-radius: 10px; padding: 2px 8px; font-weight: 600; }
QLabel#studioMark { background: $brand; border: none; border-radius: 10px; }
QLabel#studioStatus { background: $control; border: none; border-radius: 13px; padding: 5px 11px; font-weight: 600; }
QLabel#studioBrand, QLabel#studioHeading, QLabel#studioTitle { font-weight: 600; }
QLabel#studioMuted { color: $muted; }
QLabel#studioLabel { color: $outline; font-weight: 600; }
QLabel#studioSectionHeader { color: $muted; font-weight: 600; letter-spacing: 0.6px; }
QFrame#studioDivider { background: $divider; }
QPushButton { background: $control; color: $text; border: none; border-radius: 14px; min-height: 20px; padding: 6px 15px; font-weight: 600; }
QPushButton:hover { background: $hover; }
QPushButton:pressed { background: $raised; }
QPushButton[primary="true"] { background: $primary; color: $on_primary; border: none; }
QPushButton[primary="true"]:hover, QPushButton[primary="true"]:pressed { background: $accent; }
QPushButton[danger="true"]:enabled { background: $danger; color: $coral; border: none; }
QPushButton[danger="true"]:enabled:hover { background: $danger_hover; }
QPushButton:focus, QPushButton[primary="true"]:focus { border: 1.5px solid $primary; }
QPushButton[primary="true"]:focus { border: 1.5px solid $on_primary; }
QPushButton:disabled, QPushButton[primary="true"]:disabled { background: $raised; color: $outline; border: none; }
QPushButton[rescanning="true"]:disabled { background: $brand; color: $primary; border: none; }
QTabWidget::pane { border: none; background: transparent; }
QTabBar { background: $segment_track; border-radius: 12px; padding: 3px; }
QTabBar::tab { background: transparent; color: $muted; border: none; border-radius: 9px; padding: 7px 14px; margin: 2px; font-weight: 500; }
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { background: $segment_active; color: $text; font-weight: 600; }
QAbstractItemView { background: $surface; alternate-background-color: $raised; selection-background-color: $selection; selection-color: $text; }
QTableWidget { background: $surface; border: 1px solid $card_border; border-radius: 14px; gridline-color: $grid; outline: 0; }
QTableWidget::item { padding: 8px 14px; border-bottom: 1px solid $grid; }
QTableWidget::item:hover:!selected { background: $raised; }
QHeaderView::section { background: $surface; color: $muted; border: none; border-bottom: 1px solid $divider; padding: 10px 14px; font-weight: 600; text-transform: uppercase; }
QProgressBar { border: none; border-radius: 4px; background: $inset; min-height: 8px; max-height: 8px; }
QProgressBar::chunk { background: $primary; border-radius: 4px; }
QProgressBar#studioEncodeProgress::chunk { background: $encode; }
QPlainTextEdit, QLineEdit, QAbstractSpinBox, QComboBox { background: $inset; border: 1.5px solid transparent; border-radius: 11px; padding: 7px 12px; selection-background-color: $selection; selection-color: $text; }
QPlainTextEdit:focus, QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus { border: 1.5px solid $primary; }
QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled { background: $raised; color: $outline; }
QComboBox { padding-right: 26px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 22px; border: none; background: transparent; }
QComboBox::down-arrow { width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid $muted; margin-right: 8px; }
QComboBox::down-arrow:hover { border-top-color: $text; }
QComboBox::down-arrow:disabled { border-top-color: $outline; }
QCheckBox { spacing: 8px; color: $text; }
QCheckBox:disabled { color: $outline; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1.5px solid $outline; border-radius: 5px; background: $inset; }
QCheckBox::indicator:hover { border-color: $primary; }
QCheckBox::indicator:checked { background: $primary; border: 2px solid $surface; }
QCheckBox::indicator:disabled { background: $raised; border-color: $divider; }
QFrame#studioMetricStrip { background: $surface; border: 1px solid $card_border; border-radius: 14px; }
QFrame#studioMetricStrip QLabel { background: transparent; border: none; }
QPlainTextEdit#studioJobActivity { border: none; background: transparent; padding: 0; }
QComboBox QAbstractItemView, QMenu { background: $surface; border: 1px solid $divider; border-radius: 12px; padding: 4px; }
QMenu::item { border-radius: 8px; padding: 6px 12px; }
QMenu::item:selected { background: $selection; color: $text; }
QMenu::item:disabled { color: $outline; }
QMenu::separator { height: 1px; background: $divider; margin: 4px 8px; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 2px; }
QScrollBar:horizontal { height: 8px; background: transparent; margin: 2px; }
QScrollBar::handle { background: $divider; border-radius: 4px; min-height: 24px; min-width: 24px; }
QScrollBar::handle:hover { background: $outline; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QToolTip { background: $surface; color: $text; border: 1px solid $divider; border-radius: 8px; padding: 5px 8px; }
""")
