"""Лента: линейка, кадры видео, выделение, удалённые и ускоренные куски."""
import threading

import av
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import QWidget

import theme

STEPS = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)


class Thumbs(QObject):
    """Достаёт мелкие кадры в фоне."""
    ready = Signal(int, int, QImage)  # поколение, номер, картинка
    COUNT = 60
    HEIGHT = 52

    def __init__(self, parent=None):
        super().__init__(parent)
        self.generation = 0
        self.thread = None

    def start(self, path, duration):
        self.stop()
        self.thread = threading.Thread(target=self._work, args=(path, duration, self.generation),
                                       daemon=True)
        self.thread.start()

    def stop(self):
        self.generation += 1
        if self.thread:
            self.thread.join(3)
            self.thread = None

    def _work(self, path, duration, generation):
        # сначала редкие кадры по всей длине, потом промежутки между ними
        order = sorted(range(self.COUNT), key=lambda i: (i % 8 != 0, i % 4 != 0, i % 2 != 0, i))
        try:
            with av.open(path) as c:
                v = c.streams.video[0]
                base = c.start_time or 0
                for i in order:
                    if generation != self.generation:
                        return
                    t = (i + 0.5) / self.COUNT * duration
                    try:
                        c.seek(int(t * av.time_base) + base, backward=True)
                        frame = self._keyframe(c, v)
                    except av.error.FFmpegError:
                        continue
                    if frame is None:
                        continue
                    w = max(16, round(frame.width * self.HEIGHT / frame.height / 2) * 2)
                    turn = getattr(frame, "rotation", 0)
                    small = frame.reformat(w, self.HEIGHT, "rgb24")
                    plane = small.planes[0]
                    image = QImage(bytes(plane), small.width, small.height, plane.line_size,
                                   QImage.Format_RGB888).copy()
                    if turn:
                        image = image.transformed(QTransform().rotate(-turn))
                        image = image.scaledToHeight(self.HEIGHT, Qt.SmoothTransformation)
                    if generation == self.generation:
                        self.ready.emit(generation, i, image)
        except (av.error.FFmpegError, OSError, ValueError, RuntimeError):
            pass  # лента обойдётся без картинок

    @staticmethod
    def _keyframe(container, stream):
        """Первый ключевой кадр с текущего места, остальные даже не декодируем."""
        for packet in container.demux(stream):
            if packet.is_keyframe:
                frames = stream.codec_context.decode(packet) or stream.codec_context.decode(None)
                stream.codec_context.flush_buffers()
                return frames[0] if frames else None
        return None


class Timeline(QWidget):
    seeked = Signal(float)
    startDropped = Signal(float)
    endDropped = Signal(float)
    selected = Signal()
    viewChanged = Signal()
    PAD, RULER, TRACK, GRIP = 14, 20, 52, 10

    def __init__(self):
        super().__init__()
        self.setFixedHeight(self.RULER + self.TRACK + 6)
        self.setMouseTracking(True)
        self.setToolTip("Проведи мышкой, чтобы выделить кусок. Колёсико приближает.")
        self.project = None
        self.duration = 0.0
        self.pos = 0.0
        self.sel = None  # (начало, конец) выделенного куска
        self.ghost = {}  # куда сейчас тянут края видео
        self.drag = None
        self.grab_dx = 0  # чтобы ручка не прыгала под курсор при захвате
        self.moved = False
        self.view_from, self.view_span = 0.0, 0.0
        self.thumbs = Thumbs(self)
        self.thumbs.ready.connect(self.on_thumb)
        self.images = {}

    def open(self, project, path):
        self.project, self.duration = project, project.duration
        self.pos, self.sel, self.drag, self.ghost = 0.0, None, None, {}
        self.view_from, self.view_span = 0.0, self.duration
        self.images = {}
        self.thumbs.start(path, self.duration)
        self.viewChanged.emit()
        self.update()

    def on_thumb(self, generation, i, image):
        if generation == self.thumbs.generation:
            self.images[i] = image
            self.update()

    @property
    def start(self):
        return self.ghost.get("start", self.project.start_at() if self.project else 0.0)

    @property
    def end(self):
        return self.ghost.get("end", self.project.end if self.project else 0.0)

    # --- масштаб ---
    def x(self, t):
        span = self.view_span or 1
        return self.PAD + (self.width() - 2 * self.PAD) * (t - self.view_from) / span

    def t(self, x):
        k = (x - self.PAD) / max(1, self.width() - 2 * self.PAD)
        return min(self.duration, max(0.0, self.view_from + k * self.view_span))

    def zoomed(self):
        return self.view_span < self.duration * 0.999

    def set_view(self, start, span=None):
        span = min(self.duration, max(min(0.5, self.duration), span or self.view_span))
        self.view_span = span
        self.view_from = min(max(0.0, start), self.duration - span)
        self.viewChanged.emit()
        self.update()

    def zoom(self, factor, at=None):
        if self.duration:
            at = self.pos if at is None else at
            span = min(self.duration, max(min(0.5, self.duration), self.view_span * factor))
            k = (at - self.view_from) / self.view_span
            self.set_view(at - (k if 0 <= k <= 1 else 0.5) * span, span)

    def follow(self):
        """При проигрывании приближенная лента едет за белой чертой."""
        if self.zoomed() and not self.drag and not (
                self.view_from <= self.pos <= self.view_from + self.view_span):
            self.set_view(self.pos - self.view_span * 0.05)

    def wheelEvent(self, e):
        d = e.angleDelta()
        if not self.duration:
            return
        if d.x() or e.modifiers() & Qt.ShiftModifier:
            self.set_view(self.view_from - (d.x() or d.y()) / 120 * self.view_span * 0.1)
        elif d.y():
            self.zoom(0.8 ** (d.y() / 120), self.t(e.position().x()))
        e.accept()

    # --- рисование ---
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        left, right = self.PAD, self.width() - self.PAD
        track = QRectF(left, self.RULER, right - left, self.TRACK)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.RAISED))
        p.drawRoundedRect(track, 5, 5)
        if not self.duration:
            return
        self._ruler(p, left, right)
        p.save()
        p.setClipRect(track)
        self._film(p, track)
        a, b = self.x(self.start), self.x(self.end)
        for lo, hi in ((left, a), (b, right)):
            if hi > lo:
                p.fillRect(QRectF(lo, track.y(), hi - lo, track.height()), QColor(16, 18, 23, 205))
        for s, e, rate in self.project.effective():
            self._edit(p, QRectF(self.x(s), track.y(), self.x(e) - self.x(s), track.height()), rate)
        if self.sel:
            r = QRectF(self.x(self.sel[0]), track.y() + 1, self.x(self.sel[1]) - self.x(self.sel[0]),
                       track.height() - 2)
            p.fillRect(r, QColor(76, 141, 255, 80))
            p.setPen(QPen(QColor("#9cc2ff"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
        p.restore()
        p.setPen(Qt.NoPen)
        for x, on in ((a - self.GRIP, a >= left - 1), (b, b <= right + 1)):
            if on and left - self.GRIP - 1 <= x <= right + 1:
                grip = QRectF(x, track.y() - 2, self.GRIP, track.height() + 4)
                p.setBrush(QColor(theme.YELLOW))
                p.drawRoundedRect(grip, 3, 3)
                p.setBrush(QColor("#5b3d00"))
                p.drawRect(QRectF(grip.center().x() - 0.75, grip.center().y() - 8, 1.5, 16))
        x = self.x(self.pos)
        if left - 1 <= x <= right + 1:
            p.setBrush(QColor("white"))
            p.drawRect(QRectF(x - 1, 8, 2, self.height() - 8))
            p.drawPolygon(QPolygonF([QPointF(x - 6, 4), QPointF(x + 6, 4), QPointF(x, 13)]))

    def _ruler(self, p, left, right):
        per_px = self.view_span / max(1, right - left)
        step = next((s for s in STEPS if s / per_px >= 80), 7200)
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        n = int(self.view_from / step)
        while n * step <= self.view_from + self.view_span + 1e-6:
            t, x = n * step, self.x(n * step)
            n += 1
            if x < left - 1:
                continue
            p.setPen(QColor(theme.LINE))
            p.drawLine(QPointF(x, 14), QPointF(x, self.RULER - 1))
            text = f"{int(t) // 60}:{int(t) % 60:02}" if t < 3600 else \
                f"{int(t) // 3600}:{int(t) // 60 % 60:02}:{int(t) % 60:02}"
            if step < 1:
                text += f".{round(t * 10) % 10}"
            p.setPen(QColor(theme.DIM))
            if x + 4 + p.fontMetrics().horizontalAdvance(text) <= self.width():
                p.drawText(QPointF(x + 4, 13), text)

    def _film(self, p, track):
        if not self.images:
            return
        any_image = next(iter(self.images.values()))
        w = max(24.0, any_image.width() * track.height() / any_image.height())
        x = track.x()
        while x < track.right():
            i = int(self.t(x + w / 2) / self.duration * Thumbs.COUNT)
            best = min(self.images, key=lambda k: abs(k - i))
            p.drawImage(QRectF(x, track.y(), w, track.height()), self.images[best])
            x += w

    def _edit(self, p, r, rate):
        color = QColor(theme.VIOLET if rate else theme.RED)
        if not rate:
            p.fillRect(r, QColor(28, 16, 19, 215))
            p.save()
            p.setClipRect(r, Qt.IntersectClip)
            p.setPen(QPen(QColor(240, 82, 90, 90), 2))
            x = r.x() - r.height()
            while x < r.right():
                p.drawLine(QPointF(x, r.bottom()), QPointF(x + r.height(), r.top()))
                x += 12
            p.restore()
        else:
            p.fillRect(r, QColor(color.red(), color.green(), color.blue(), 120))
        p.fillRect(QRectF(r.x(), r.bottom() - 4, r.width(), 4), color)
        text = f"×{rate}" if rate else "удалено"
        font = p.font()
        font.setPixelSize(12)
        font.setBold(True)
        p.setFont(font)
        width = p.fontMetrics().horizontalAdvance(text) + 12
        if r.width() >= width + 4:
            tag = QRectF(r.center().x() - width / 2, r.center().y() - 10, width, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(16, 18, 23, 200))
            p.drawRoundedRect(tag, 5, 5)
            p.setPen(QColor("white"))
            p.drawText(tag, Qt.AlignCenter, text)

    # --- мышь ---
    def hit(self, pos):
        x = pos.x()
        if pos.y() < self.RULER - 3:
            return "pos"
        if self.sel:  # края выделения важнее ручек, пока оно есть
            a, b = self.x(self.sel[0]), self.x(self.sel[1])
            near = min((abs(x - a), "sel_a"), (abs(x - b), "sel_b"))
            if near[0] <= 6:
                return near[1]
        if -self.GRIP - 3 <= x - self.x(self.start) <= 2:
            return "start"
        if -2 <= x - self.x(self.end) <= self.GRIP + 3:
            return "end"
        return "new"

    def mousePressEvent(self, e):
        if not self.duration or e.button() != Qt.LeftButton:
            return
        x = e.position().x()
        self.drag, self.moved, self.press_x = self.hit(e.position()), False, x
        at = {"start": self.start, "end": self.end}
        if self.sel:
            at.update(sel_a=self.sel[0], sel_b=self.sel[1])
        self.grab_dx = x - self.x(at[self.drag]) if self.drag in at else 0
        if self.drag == "pos":
            self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        if not self.drag:
            if self.duration:
                kind = self.hit(e.position())
                self.setCursor(Qt.PointingHandCursor if kind == "pos" else
                               Qt.IBeamCursor if kind == "new" else Qt.SizeHorCursor)
            return
        x = e.position().x()
        if self.drag == "new" and not self.moved and abs(x - self.press_x) < 5:
            return
        self.moved = True
        t = self.t(x - self.grab_dx)
        if self.drag == "start":
            self.ghost["start"] = t = min(t, self.end)
        elif self.drag == "end":
            self.ghost["end"] = t = max(t, self.start)
        elif self.drag == "new":
            other = self.t(self.press_x)
            self.sel = (min(t, other), max(t, other))
        elif self.drag in ("sel_a", "sel_b"):
            other = self.sel[1] if self.drag == "sel_a" else self.sel[0]
            if (t > other) == (self.drag == "sel_a") and t != other:  # край перетащили через другой
                self.drag = "sel_b" if self.drag == "sel_a" else "sel_a"
            self.sel = (min(t, other), max(t, other))
        if self.drag not in ("pos", "start", "end"):
            self.selected.emit()
        self.pos = t
        self.seeked.emit(t)
        self.update()

    def mouseReleaseEvent(self, e):
        drag, self.drag = self.drag, None
        moved, self.moved = self.moved, False
        ghost, self.ghost = self.ghost, {}
        if drag == "new" and not moved:
            t = self.t(e.position().x())
            edit = self.project.edit_at(t)
            self.sel = edit[:2] if edit else None  # клик по готовому куску выделяет его
            self.pos = t
            self.selected.emit()
            self.seeked.emit(t)
        elif moved and drag == "start":
            self.startDropped.emit(ghost["start"])
        elif moved and drag == "end":
            self.endDropped.emit(ghost["end"])
        self.update()
