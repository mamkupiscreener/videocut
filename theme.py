"""Тёмная тема и нарисованные значки (чтобы не зависеть от шрифтов Windows)."""
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF

BG, PANEL, RAISED, LINE = "#14161b", "#1d2027", "#2a2e38", "#343946"
TEXT, DIM = "#e9ebf1", "#98a0b3"
BLUE, YELLOW, RED, VIOLET = "#4c8dff", "#ffb020", "#f0525a", "#9b6bff"
GREEN = "#3ecf7a"

QSS = f"""
* {{ font-size: 13px; }}
QMainWindow, QDialog, QMessageBox, QWidget#root {{ background: {BG}; }}
QLabel, QCheckBox {{ color: {TEXT}; background: transparent; }}
QLabel[role="dim"] {{ color: {DIM}; }}
QLabel[role="title"] {{ font-weight: 600; font-size: 14px; }}
QLabel[role="time"] {{ font-size: 15px; font-weight: 600; }}
QLabel:disabled, QCheckBox:disabled {{ color: #5d6475; }}
QFrame[role="card"] {{ background: {PANEL}; border-radius: 10px; }}
QPushButton {{ background: {RAISED}; color: {TEXT}; border: 1px solid {LINE};
    border-radius: 7px; padding: 6px 12px; }}
QPushButton:hover {{ background: #353a47; }}
QPushButton:pressed {{ background: #22252d; }}
QPushButton:checked {{ background: {YELLOW}; color: #1b1405; border-color: {YELLOW}; }}
QPushButton:disabled {{ color: #5d6475; background: #1f2229; border-color: #282c36; }}
QPushButton[role="main"] {{ background: {BLUE}; border-color: {BLUE}; color: white; font-weight: 600; }}
QPushButton[role="main"]:hover {{ background: #639cff; }}
QPushButton[role="main"]:disabled {{ background: #26344f; border-color: #26344f; color: #6f7f9f; }}
QPushButton[role="tube"]:enabled {{ background: #d9303a; border-color: #d9303a; color: white; font-weight: 600; }}
QPushButton[role="tube"]:enabled:hover {{ background: {RED}; }}
QPushButton[role="danger"]:enabled {{ background: #45252b; border-color: #6d3038; color: #ff9ea3; }}
QPushButton[role="danger"]:enabled:hover {{ background: #5a2c34; }}
QPushButton[role="speed"] {{ min-width: 26px; padding: 6px 8px; font-weight: 600; }}
QPushButton[role="speed"]:enabled {{ background: #322a4d; border-color: #4e3f80; color: #cdbbff; }}
QPushButton[role="speed"]:enabled:hover {{ background: #41366a; }}
QPushButton[role="play"] {{ background: {BLUE}; border: none; border-radius: 20px; padding: 0; }}
QPushButton[role="play"]:hover {{ background: #639cff; }}
QPushButton[role="play"]:disabled {{ background: #26344f; }}
QPushButton[role="flat"] {{ background: transparent; border: none; padding: 6px; }}
QPushButton[role="flat"]:hover {{ background: {RAISED}; }}
QLineEdit, QComboBox {{ background: {BG}; color: {TEXT}; border: 1px solid {LINE};
    border-radius: 7px; padding: 6px 9px; selection-background-color: {BLUE}; }}
QLineEdit:focus {{ border-color: {BLUE}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: #5d6475; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url(@ARROW@); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE};
    selection-background-color: {BLUE}; outline: none; }}
QCheckBox {{ spacing: 7px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid #596174;
    background: {BG}; }}
QCheckBox::indicator:checked {{ background: {BLUE}; border-color: {BLUE}; image: url(@CHECK@); }}
QCheckBox::indicator:checked:disabled {{ background: #35507f; border-color: #35507f; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {BLUE}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }}
QProgressBar {{ background: {BG}; border: 1px solid {LINE}; border-radius: 6px; color: {TEXT};
    text-align: center; height: 16px; }}
QProgressBar::chunk {{ background: {BLUE}; border-radius: 5px; }}
QScrollBar:horizontal {{ background: {PANEL}; height: 10px; border-radius: 5px; }}
QScrollBar::handle:horizontal {{ background: #4a5163; border-radius: 5px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none; border: none; width: 0; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px; }}
"""


def _shape(name):
    """Контур значка в квадрате 24×24: (путь для заливки, путь для обводки)."""
    fill, line = QPainterPath(), QPainterPath()

    def poly(*pts):
        fill.addPolygon(QPolygonF([QPointF(*p) for p in pts]))
        fill.closeSubpath()
    if name == "play":
        poly((8, 5), (8, 19), (19, 12))
    elif name == "pause":
        fill.addRoundedRect(QRectF(7, 5, 3.6, 14), 1, 1)
        fill.addRoundedRect(QRectF(13.4, 5, 3.6, 14), 1, 1)
    elif name in ("prev", "next"):
        poly((18, 6), (18, 18), (8.5, 12))
        fill.addRect(QRectF(6, 6, 2, 12))
    elif name in ("back", "forward"):
        line.moveTo(14.5, 6)
        line.lineTo(8.5, 12)
        line.lineTo(14.5, 18)
    elif name == "undo":
        line.moveTo(8.5, 5)
        line.lineTo(4.5, 9)
        line.lineTo(8.5, 13)
        line.moveTo(4.5, 9)
        line.lineTo(14, 9)
        line.arcTo(QRectF(9.5, 9, 10, 10), 90, -180)
        line.lineTo(9, 19)
    elif name == "sound":
        poly((4, 9.5), (8, 9.5), (12.5, 5.5), (12.5, 18.5), (8, 14.5), (4, 14.5))
        line.arcMoveTo(QRectF(11, 7.5, 8, 9), -50)
        line.arcTo(QRectF(11, 7.5, 8, 9), -50, 100)
    elif name == "check":
        line.moveTo(6, 12.5)
        line.lineTo(10.5, 17)
        line.lineTo(18.5, 7.5)
    elif name == "down":
        line.moveTo(5, 9)
        line.lineTo(12, 16)
        line.lineTo(19, 9)
    return fill, line


def pixmap(name, color=TEXT, size=24, scale=3):
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size * scale / 24, size * scale / 24)
    if name in ("next", "forward"):  # зеркальные к prev и back
        p.translate(24, 0)
        p.scale(-1, 1)
    fill, line = _shape(name)
    p.fillPath(fill, QColor(color))
    p.strokePath(line, QPen(QColor(color), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.end()
    pm.setDevicePixelRatio(scale)
    return pm


def icon(name, color=TEXT):
    result = QIcon(pixmap(name, color))
    result.addPixmap(pixmap(name, "#5d6475"), QIcon.Disabled)
    return result


def apply(app, folder):
    """folder — куда положить картинки галочки и стрелки, стили умеют брать её только из файла."""
    app.setStyle("Fusion")
    pal = QPalette()
    for role, color in ((QPalette.Window, BG), (QPalette.Base, BG), (QPalette.Button, RAISED),
                        (QPalette.AlternateBase, PANEL), (QPalette.WindowText, TEXT),
                        (QPalette.Text, TEXT), (QPalette.ButtonText, TEXT),
                        (QPalette.PlaceholderText, DIM), (QPalette.Highlight, BLUE),
                        (QPalette.HighlightedText, "#ffffff"), (QPalette.Link, "#7fb0ff"),
                        (QPalette.ToolTipBase, RAISED), (QPalette.ToolTipText, TEXT)):
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    sheet = QSS
    for key, name, color, size in (("@CHECK@", "check", "white", 16), ("@ARROW@", "down", DIM, 12)):
        path = f"{folder}/{name}.png".replace("\\", "/")
        pixmap(name, color, size, 1).save(path)
        sheet = sheet.replace(key, f'"{path}"')
    app.setStyleSheet(sheet)


def dark_title(window):
    """Тёмный заголовок окна в Windows 10 (20H1) и новее.

    Диалогам звать только из showEvent: если создать их окно раньше, Qt теряет окно плеера
    в главном окне, и картинка пропадает насовсем.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(window.winId())), 20, ctypes.byref(on), 4)
    except (OSError, AttributeError):
        pass
