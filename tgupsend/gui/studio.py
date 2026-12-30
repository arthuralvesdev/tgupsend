"""Native Qt presentation tokens for the tgupsend Studio interface."""

from functools import lru_cache
from string import Template

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QIconEngine, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy

PRIMARY, GREEN, AMBER, CORAL, MUTED, OUTLINE = "primary", "green", "amber", "coral", "muted", "outline"
_TONES = (PRIMARY, GREEN, AMBER, CORAL, MUTED, OUTLINE)

_DARK = dict(
    canvas="#111316", surface="#181b20", inset="#0d0f12", raised="#1e2228",
    control="#252a31", hover="#303640", divider="#2e3640", grid="#242b33", badge="#1c2026",
    text="#e6e9ee", muted="#aeb8c4", outline="#7f8b98", primary="#7cc8ff",
    green="#45d89c", amber="#ffb86e", coral="#ff9d96", accent="#0ea5e9", encode="#00a572",
    on_primary="#002b40", selection="#203e54", brand="#152b3b", brand_border="#3c5c73",
    danger="#3d1e22", danger_hover="#5c232a",
)
_COLORS = {
    "dark": _DARK,
    "dark_oled": _DARK | dict(
        canvas="#000000", surface="#0b0c0e", inset="#060708", raised="#141619",
        control="#1e2126", hover="#282c33", divider="#262b30", grid="#1b1f24",
        badge="#121417", text="#eef0f3", muted="#b5bec9", outline="#828d99",
        brand="#0e1e2b", brand_border="#2f4a5e",
    ),
    "light": dict(
        canvas="#f3f5f8", surface="#ffffff", inset="#f7f9fb", raised="#edf1f5",
        control="#e8edf2", hover="#dce4ec", divider="#d0d8e0", grid="#e2e8ee", badge="#edf1f5",
        text="#16202a", muted="#4a5b6c", outline="#607080", primary="#005e8c",
        green="#006644", amber="#8a4b00", coral="#b3262e", accent="#006c9c", encode="#008057",
        on_primary="#ffffff", selection="#d4e9f6", brand="#e4f3fc", brand_border="#8fb4cc",
        danger="#fce8e8", danger_hover="#f7d4d4",
    ),
}


def theme_color(role):
    return QColor(_COLORS[QApplication.instance().property("studioTheme") or "dark"][role])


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
        (QPalette.PlaceholderText, "outline"), (QPalette.Highlight, "selection"),
        (QPalette.HighlightedText, "text"), (QPalette.ToolTipBase, "control"),
        (QPalette.ToolTipText, "text"), (QPalette.Link, PRIMARY),
        (QPalette.Light, "hover"), (QPalette.Midlight, "control"), (QPalette.Mid, "divider"),
        (QPalette.Dark, "grid"), (QPalette.Shadow, "canvas"),
        (QPalette.BrightText, "coral"),
    ):
        palette.setColor(role, QColor(colors[token]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(colors["outline"]))
    app.setPalette(palette)
    tones = "\n".join(
        f'QLabel[tone="{tone}"], QLabel#studioMuted[tone="{tone}"] {{ color: {colors[tone]}; }}'
        f'QLabel#studioStatus[tone="{tone}"] {{ color: {colors[tone]}; border-color: {colors[tone]}; }}'
        f'QFrame#studioRescanBanner[tone="{tone}"] {{ border-color: {colors[tone]}; }}'
        for tone in _TONES
    )
    app.setStyleSheet(_STYLES.substitute(colors) + tones + f"""
QLabel#studioBrand {{ font-size: {_font_size(16)}; }}
QLabel#studioHeading {{ font-size: {_font_size(22)}; }}
QLabel#studioTitle {{ font-size: {_font_size(14)}; }}
QLabel#studioMuted {{ font-size: {_font_size(12)}; }}
QLabel#studioLabel, QHeaderView::section {{ font-size: {_font_size(11)}; }}
QLabel#studioNewBadge {{ font-size: {_font_size(10)}; }}
""")


_STYLES = Template("""
QMainWindow, QWidget#studioCanvas { background: $canvas; }
QDialog, QFrame#studioHeader, QStatusBar { background: $surface; }
QFrame#studioHeader { border-bottom: 1px solid $divider; }
QStatusBar { border-top: 1px solid $divider; padding: 4px 16px; }
QStatusBar::item { border: none; }
#studioCard { background: $surface; border: 1px solid $divider; border-radius: 6px; }
#studioCard[newFolder="true"] { border-color: $green; }
QFrame#studioRescanBanner { background: $surface; border: 1px solid $divider; border-radius: 6px; }
QFrame#studioRescanBanner QLabel { background: transparent; border: none; }
#studioInset { background: $inset; border: 1px solid $divider; border-radius: 6px; }
#studioCard QLabel, #studioInset QLabel { background: transparent; border: none; }
#studioCard QLabel#studioNewBadge, QLabel#studioNewBadge { background: $badge; color: $green; border: 1px solid $green; border-radius: 4px; padding: 1px 6px; font-weight: 600; }
QLabel#studioMark { background: $brand; border: 1px solid $brand_border; border-radius: 5px; }
QLabel#studioStatus { background: $badge; border: 1px solid $divider; border-radius: 4px; padding: 4px 8px; font-weight: 600; }
QLabel#studioBrand, QLabel#studioHeading, QLabel#studioTitle { font-weight: 600; }
QLabel#studioMuted { color: $muted; }
QLabel#studioLabel { color: $outline; }
QFrame#studioDivider { background: $divider; }
QPushButton { background: $control; color: $text; border: 1px solid $divider; border-radius: 6px; padding: 7px 12px; font-weight: 500; }
QPushButton:hover { background: $hover; }
QPushButton:pressed { background: $raised; }
QPushButton[primary="true"] { background: $primary; color: $on_primary; border-color: $primary; }
QPushButton[primary="true"]:hover, QPushButton[primary="true"]:pressed { background: $accent; }
QPushButton[danger="true"]:enabled { background: $danger; color: $coral; }
QPushButton[danger="true"]:enabled:hover { background: $danger_hover; }
QPushButton:focus, QPushButton[primary="true"]:focus { border: 1px solid $primary; }
QPushButton[primary="true"]:focus { border-color: $on_primary; }
QPushButton:disabled, QPushButton[primary="true"]:disabled { background: $raised; color: $outline; border-color: $divider; }
QPushButton[rescanning="true"]:disabled { background: $brand; color: $primary; border-color: $primary; }
QTabWidget::pane { border: none; border-top: 1px solid $divider; }
QTabBar::tab { background: $canvas; color: $muted; border-bottom: 2px solid transparent; padding: 8px 15px; }
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { color: $primary; border-color: $primary; }
QAbstractItemView { background: $surface; alternate-background-color: $raised; selection-background-color: $selection; selection-color: $text; }
QTableWidget { border: 1px solid $divider; border-radius: 6px; gridline-color: $divider; outline: 0; }
QTableWidget::item { padding: 3px 14px; border-bottom: 1px solid $grid; }
QTableWidget::item:hover:!selected { background: $raised; }
QHeaderView::section { background: $raised; color: $muted; border: none; border-bottom: 1px solid $divider; padding: 8px 14px; }
QProgressBar { border: none; border-radius: 4px; background: $inset; min-height: 8px; max-height: 8px; }
QProgressBar::chunk { background: $accent; border-radius: 4px; }
QProgressBar#studioEncodeProgress::chunk { background: $encode; }
QPlainTextEdit, QLineEdit, QAbstractSpinBox, QComboBox { background: $inset; border: 1px solid $divider; border-radius: 6px; padding: 6px 9px; selection-background-color: $selection; selection-color: $text; }
QPlainTextEdit:focus, QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus { border-color: $primary; }
QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled { background: $raised; color: $outline; }
QComboBox { padding-right: 26px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 22px; border: none; background: transparent; }
QComboBox::down-arrow { width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid $muted; margin-right: 6px; }
QComboBox::down-arrow:hover { border-top-color: $text; }
QComboBox::down-arrow:disabled { border-top-color: $outline; }
QCheckBox { spacing: 8px; color: $text; }
QCheckBox:disabled { color: $outline; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid $outline; border-radius: 4px; background: $inset; }
QCheckBox::indicator:hover { border-color: $primary; }
QCheckBox::indicator:checked { background: $primary; border: 2px solid $surface; }
QCheckBox::indicator:disabled { background: $raised; border-color: $divider; }
QFrame#studioMetricStrip { background: $surface; border: 1px solid $divider; border-radius: 6px; }
QFrame#studioMetricStrip QLabel { background: transparent; border: none; }
QPlainTextEdit#studioJobActivity { border: none; padding: 0; }
QComboBox QAbstractItemView, QMenu { background: $raised; }
QMenu::item:selected { background: $selection; color: $text; }
QMenu::item:disabled { color: $outline; }
QMenu::separator { height: 1px; background: $divider; margin: 4px 8px; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { width: 10px; background: $canvas; margin: 0; }
QScrollBar:horizontal { height: 10px; background: $canvas; margin: 0; }
QScrollBar::handle { background: $divider; border-radius: 4px; min-height: 22px; min-width: 22px; }
QScrollBar::handle:hover { background: $outline; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QToolTip { background: $control; color: $text; border: 1px solid $divider; }
""")
