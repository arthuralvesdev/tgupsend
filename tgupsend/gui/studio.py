"""Native Qt presentation tokens for the tgupsend Studio interface."""
from pathlib import Path
import sys

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy

PRIMARY = "#89ceff"
GREEN = "#4edea3"
AMBER = "#ffb86e"
CORAL = "#ffb4ab"
MUTED = "#bec8d2"
OUTLINE = "#88929b"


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

    def _elide(self):
        super().setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideMiddle, self.contentsRect().width()))


def icon(kind, color=PRIMARY):
    """Small vector line icons, rendered locally without a remote icon font."""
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
    }[kind]
    pix = QPixmap(40, 40)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(color), 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if kind in {"info", "check"}:
        painter.drawEllipse(2, 2, 16, 16)
    if kind == "settings":
        painter.drawEllipse(7, 7, 6, 6)
    for line in lines:
        for a, b in zip(line, line[1:]):
            painter.drawLine(QPointF(*a), QPointF(*b))
    painter.end()
    return QIcon(pix)


def mono(size=12):
    font = QFont("Space Mono")
    font.setPixelSize(size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def apply_theme(app):
    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in (
        (QPalette.Window, "#121416"), (QPalette.WindowText, "#e2e2e5"),
        (QPalette.Base, "#0c0e10"), (QPalette.AlternateBase, "#1e2022"),
        (QPalette.Text, "#e2e2e5"), (QPalette.Button, "#282a2c"),
        (QPalette.ButtonText, "#e2e2e5"), (QPalette.PlaceholderText, OUTLINE),
        (QPalette.Highlight, "#234359"), (QPalette.HighlightedText, "#e2e2e5"),
    ):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "assets" / "fonts"
    for path in sorted(root.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))
    font = QFont("Geist")
    font.setPixelSize(13)
    app.setFont(font)
    app.setStyleSheet(STYLES)


STYLES = """
QWidget { color: #e2e2e5; }
QMainWindow, QDialog, QWidget#studioCanvas { background: #121416; }
QFrame#studioHeader, QStatusBar { background: #1a1c1e; }
QFrame#studioHeader { border-bottom: 1px solid #3e4850; }
QStatusBar { border-top: 1px solid #3e4850; padding: 4px 16px; }
QStatusBar::item { border: none; }
#studioCard { background: #1a1c1e; border: 1px solid #3e4850; border-radius: 6px; }
#studioInset { background: #0c0e10; border: 1px solid #3e4850; border-radius: 6px; }
#studioCard QLabel, #studioInset QLabel { background: transparent; border: none; }
QLabel#studioBrand { font-family: 'Space Grotesk'; font-size: 16px; font-weight: 600; }
QLabel#studioHeading { font-family: 'Space Grotesk'; font-size: 22px; font-weight: 600; }
QLabel#studioTitle { font-size: 14px; font-weight: 600; }
QLabel#studioMuted { color: #bec8d2; font-size: 12px; }
QLabel#studioLabel { color: #88929b; font-size: 11px; }
QFrame#studioDivider { background: #3e4850; }
QPushButton { background: #282a2c; color: #e2e2e5; border: 1px solid #3e4850; border-radius: 6px; padding: 7px 12px; font-weight: 500; }
QPushButton:hover { background: #333537; }
QPushButton:focus { border-color: #89ceff; }
QPushButton:pressed { background: #1e2022; }
QPushButton[primary="true"] { background: #89ceff; color: #00344d; border-color: #89ceff; }
QPushButton[primary="true"]:hover { background: #0ea5e9; }
QPushButton[danger="true"]:enabled { background: #432125; color: #ffb4ab; }
QPushButton[danger="true"]:enabled:hover { background: #690005; }
QPushButton:disabled, QPushButton[primary="true"]:disabled { background: #1e2022; color: #88929b; border-color: #3e4850; }
QTabWidget::pane { border: none; border-top: 1px solid #3e4850; }
QTabBar::tab { background: #121416; color: #bec8d2; border-bottom: 2px solid transparent; padding: 8px 15px; }
QTabBar::tab:selected { color: #89ceff; border-color: #89ceff; }
QTabBar::tab:hover { color: #e2e2e5; }
QTableWidget { background: #1a1c1e; border: 1px solid #3e4850; border-radius: 6px; gridline-color: #3e4850; selection-background-color: #282a2c; selection-color: #e2e2e5; outline: 0; }
QTableWidget::item { padding: 3px 14px; border-bottom: 1px solid #30383e; }
QTableWidget::item:hover { background: #1e2022; }
QTableWidget::item:selected { background: #282a2c; }
QHeaderView::section { background: #1e2022; color: #bec8d2; border: none; border-bottom: 1px solid #3e4850; padding: 8px 14px; font-size: 11px; }
QProgressBar { border: none; border-radius: 4px; background: #0c0e10; min-height: 8px; max-height: 8px; }
QProgressBar::chunk { background: #0ea5e9; border-radius: 4px; }
QProgressBar#studioEncodeProgress::chunk { background: #00a572; }
QPlainTextEdit, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox { background: #0c0e10; border: 1px solid #3e4850; border-radius: 6px; padding: 6px 9px; selection-background-color: #0ea5e9; selection-color: #00344d; }
QPlainTextEdit:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #89ceff; }
QPlainTextEdit#studioJobActivity { border: none; padding: 0; }
QComboBox QAbstractItemView, QMenu { background: #1e2022; color: #e2e2e5; selection-background-color: #333537; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { width: 10px; background: #121416; margin: 0; }
QScrollBar:horizontal { height: 10px; background: #121416; margin: 0; }
QScrollBar::handle { background: #3e4850; border-radius: 4px; min-height: 22px; min-width: 22px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QToolTip { background: #282a2c; color: #e2e2e5; border: 1px solid #3e4850; }
"""
