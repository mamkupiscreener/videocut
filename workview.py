"""Экран «идёт работа» посреди окна: кольцо с процентами и сколько осталось."""
import time
from collections import deque

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

import theme


class Eta:
    """Сколько осталось, по скорости за последние секунды."""
    WINDOW = 20

    def __init__(self):
        self.points = deque()  # (время, доля готового)

    def add(self, part, now=None):
        self.points.append((time.monotonic() if now is None else now, part))
        while len(self.points) > 2 and self.points[-1][0] - self.points[1][0] >= self.WINDOW:
            self.points.popleft()

    def left(self):
        if not self.points:
            return None
        (t0, p0), (t1, p1) = self.points[0], self.points[-1]
        if t1 - t0 < 2 or p1 <= p0:
            return None
        return (1 - p1) * (t1 - t0) / (p1 - p0)


def words(seconds):
    if seconds < 5:
        return "меньше 5 с"
    if seconds < 60:
        return f"{int(seconds / 5 + 0.5) * 5} с" if seconds < 57.5 else "1 мин"
    if seconds < 600:
        tens = int(seconds / 10 + 0.5) * 10
        return f"{tens // 60} мин" + (f" {tens % 60} с" if tens % 60 else "")
    minutes = int(seconds / 60 + 0.5)
    return f"{minutes} мин" if minutes < 60 else f"{minutes // 60} ч {minutes % 60} мин"


class Ring(QWidget):
    def __init__(self):
        super().__init__()
        self.part, self.done, self.turn = 0.0, False, 0
        self.setMinimumSize(84, 84)
        self.setMaximumSize(190, 190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.spin)

    def sizeHint(self):
        return QSize(190, 190)

    def showEvent(self, _):
        self.timer.start()

    def hideEvent(self, _):
        self.timer.stop()

    def spin(self):
        if not self.done:
            self.turn = (self.turn + 5) % 360
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        size = min(self.width(), self.height())
        thick = max(6, size // 16)
        r = QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)
        r.adjust(thick, thick, -thick, -thick)

        def arc(color, start, span):
            p.setPen(QPen(QColor(color), thick, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, round((90 - start) * 16), round(-span * 16))
        arc(theme.LINE, 0, 360)
        if self.done:
            arc(theme.GREEN, 0, 360)
            side = round(size * 0.42)
            p.drawPixmap(round(r.center().x() - side / 2), round(r.center().y() - side / 2),
                         theme.pixmap("check", theme.GREEN, side))
            return
        arc("#5b6478", self.turn, 40)  # бегает по кругу, чтобы было видно, что работа идёт
        if self.part > 0:
            arc(theme.BLUE, 0, 360 * self.part)
        font = QFont(self.font())
        font.setPixelSize(max(18, size // 5))
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        p.setPen(QColor(theme.TEXT))
        p.drawText(r, Qt.AlignCenter, f"{int(self.part * 100)}%")


class WorkView(QWidget):
    def __init__(self, *buttons):
        super().__init__()
        self.ring = Ring()
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 18px; font-weight: 600;")
        self.note = QLabel()
        self.note.setProperty("role", "dim")
        self.note.setTextFormat(Qt.RichText)
        self.note.setOpenExternalLinks(True)
        self.eta = Eta()
        self.said = 0.0  # когда в последний раз обновляли «осталось», чтобы цифры не мельтешили
        rings = QHBoxLayout()
        rings.addStretch()
        rings.addWidget(self.ring, 1)
        rings.addStretch()
        row = QHBoxLayout()
        row.addStretch()
        for b in buttons:
            row.addWidget(b)
        row.addStretch()
        box = QVBoxLayout(self)
        box.setContentsMargins(8, 8, 8, 8)
        box.setSpacing(8)
        box.addStretch(1)
        box.addLayout(rings, 10)
        for w in (self.title, self.note):
            w.setAlignment(Qt.AlignCenter)
            box.addWidget(w)
        box.addLayout(row)
        box.addStretch(1)

    def start(self, title, step=""):
        self.eta, self.said = Eta(), 0.0
        self.ring.part, self.ring.done = 0.0, False
        self.title.setText(title)
        self.step = step
        self.say("считаю, сколько осталось…")

    def say(self, text):
        self.note.setText(f"{self.step}, {text}" if self.step else text[:1].upper() + text[1:])

    def advance(self, part):
        part = min(1.0, max(self.ring.part, part))
        self.ring.part = part
        self.ring.update()
        self.eta.add(part)
        left = self.eta.left()
        if left is not None and time.monotonic() - self.said >= 1:
            self.said = time.monotonic()
            self.say(f"осталось примерно {words(left)}" if left >= 5 else "почти готово")

    def finish(self, title, note):
        self.ring.done = True
        self.ring.update()
        self.title.setText(title)
        self.note.setText(note)
