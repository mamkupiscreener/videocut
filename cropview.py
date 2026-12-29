"""Рамка поверх кадра и предпросмотр обрезанной картинки."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

FULL = QRectF(0, 0, 1, 1)


class CropView(QWidget):
    """Кадр с рамкой (editing) или предпросмотр уже обрезанной картинки."""
    changed = Signal()
    dropped = Signal(QRectF)  # рамку отпустили; какой она была до этого
    GRIP = 12

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.image = None
        self.crop = QRectF(FULL)  # в долях кадра
        self.ratio = None  # ширина / высота в пикселях или None
        self.editing = False
        self.mode = None

    def set_frame(self, frame):
        if self.isVisible() and frame.isValid():
            image = frame.toImage()
            if not image.isNull():
                self.image = image
                self.update()

    def is_full(self):
        return self.crop.width() > 0.999 and self.crop.height() > 0.999

    def k(self):
        """Нужное отношение ширины к высоте в долях кадра."""
        return self.ratio * self.image.height() / self.image.width()

    def set_ratio(self, ratio):
        self.ratio = ratio
        if ratio and self.image:
            k = self.k()
            w, h = (1, 1 / k) if k >= 1 else (k, 1)
            self.crop = QRectF((1 - w) / 2, (1 - h) / 2, w, h)
            self.changed.emit()
        self.update()

    def area(self):
        """Куда на экране ложится показываемая часть кадра."""
        part = FULL if self.editing else self.crop
        w, h = self.image.width() * part.width(), self.image.height() * part.height()
        pad = self.GRIP if self.editing else 0
        k = min((self.width() - 2 * pad) / w, (self.height() - 2 * pad) / h)
        return QRectF((self.width() - w * k) / 2, (self.height() - h * k) / 2, w * k, h * k)

    def rect_on_screen(self):
        a, c = self.area(), self.crop
        return QRectF(a.x() + c.x() * a.width(), a.y() + c.y() * a.height(),
                      c.width() * a.width(), c.height() * a.height())

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        if not self.image:
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        a, iw, ih = self.area(), self.image.width(), self.image.height()
        part = FULL if self.editing else self.crop
        p.drawImage(a, self.image, QRectF(part.x() * iw, part.y() * ih,
                                          part.width() * iw, part.height() * ih))
        if not self.editing:
            return
        r = self.rect_on_screen()
        dim = QColor(0, 0, 0, 150)
        p.fillRect(QRectF(a.left(), a.top(), a.width(), r.top() - a.top()), dim)
        p.fillRect(QRectF(a.left(), r.bottom(), a.width(), a.bottom() - r.bottom()), dim)
        p.fillRect(QRectF(a.left(), r.top(), r.left() - a.left(), r.height()), dim)
        p.fillRect(QRectF(r.right(), r.top(), a.right() - r.right(), r.height()), dim)
        p.setPen(QPen(QColor(255, 255, 255, 90), 1))
        for i in (1, 2):
            x, y = r.x() + r.width() * i / 3, r.y() + r.height() * i / 3
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        p.setPen(QPen(QColor("#ffb020"), 2))
        p.drawRect(r)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffb020"))
        c = r.center()
        spots = [r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()]
        if not self.ratio:
            spots += [QPointF(c.x(), r.top()), QPointF(c.x(), r.bottom()),
                      QPointF(r.left(), c.y()), QPointF(r.right(), c.y())]
        for s in spots:
            p.drawRect(QRectF(s.x() - 5, s.y() - 5, 10, 10))

    def hit(self, pos):
        """Что под мышкой: набор сторон (например "LT"), "move" или None."""
        r, g = self.rect_on_screen(), self.GRIP
        if not r.adjusted(-g, -g, g, g).contains(pos):
            return None
        near = {s: abs(d) for s, d in (("L", pos.x() - r.left()), ("R", pos.x() - r.right()),
                                       ("T", pos.y() - r.top()), ("B", pos.y() - r.bottom()))}
        mode = ""
        for one, two in (("L", "R"), ("T", "B")):
            side = one if near[one] <= near[two] else two
            if near[side] <= g:
                mode += side
        if self.ratio and len(mode) < 2:
            mode = ""  # при заданном формате тянуть можно только за углы
        return mode or ("move" if r.contains(pos) else None)

    def mousePressEvent(self, e):
        super().mousePressEvent(e)
        if self.editing and self.image and e.button() == Qt.LeftButton:
            self.mode = self.hit(e.position())
            self.grab_pos, self.grab_crop = e.position(), QRectF(self.crop)

    def mouseReleaseEvent(self, _):
        if self.mode and self.crop != self.grab_crop:
            self.dropped.emit(self.grab_crop)
        self.mode = None

    def mouseMoveEvent(self, e):
        if not self.editing or not self.image:
            self.unsetCursor()
            return
        if not self.mode:
            self.setCursor({"L": Qt.SizeHorCursor, "R": Qt.SizeHorCursor,
                            "T": Qt.SizeVerCursor, "B": Qt.SizeVerCursor,
                            "LT": Qt.SizeFDiagCursor, "RB": Qt.SizeFDiagCursor,
                            "RT": Qt.SizeBDiagCursor, "LB": Qt.SizeBDiagCursor,
                            "move": Qt.SizeAllCursor}.get(self.hit(e.position()), Qt.ArrowCursor))
            return
        a, c = self.area(), self.grab_crop
        dx = (e.position().x() - self.grab_pos.x()) / a.width()
        dy = (e.position().y() - self.grab_pos.y()) / a.height()
        if self.mode == "move":
            self.crop = QRectF(min(max(0, c.x() + dx), 1 - c.width()),
                               min(max(0, c.y() + dy), 1 - c.height()), c.width(), c.height())
        else:
            self.crop = self.resized(c, dx, dy)
        self.changed.emit()
        self.update()

    def resized(self, c, dx, dy):
        min_w = min(1, 32 / self.image.width())
        min_h = min(1, 32 / self.image.height())
        left, top, right, bottom = c.x(), c.y(), c.x() + c.width(), c.y() + c.height()
        if self.ratio:
            k = self.k()
            to_left, to_top = "L" in self.mode, "T" in self.mode
            room_w = right if to_left else 1 - left
            room_h = bottom if to_top else 1 - top
            w = c.width() + (-dx if to_left else dx)
            w = min(max(w, min_w, min_h * k), room_w, room_h * k)
            h = w / k
            return QRectF(right - w if to_left else left, bottom - h if to_top else top, w, h)
        if "L" in self.mode:
            left = min(max(0, left + dx), right - min_w)
        if "R" in self.mode:
            right = max(min(1, right + dx), left + min_w)
        if "T" in self.mode:
            top = min(max(0, top + dy), bottom - min_h)
        if "B" in self.mode:
            bottom = max(min(1, bottom + dy), top + min_h)
        return QRectF(left, top, right - left, bottom - top)
