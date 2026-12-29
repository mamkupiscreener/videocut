"""Что сделано с видео: обрезка краёв, удалённые и ускоренные куски."""

MIN = 0.05  # короче этого куски не имеют смысла


class Project:
    """Времена в секундах исходного видео. Правка: (начало, конец, скорость), 0 = удалено."""

    def __init__(self, duration=0.0, keyframe=None):
        self.duration = duration
        self._keyframe = keyframe or (lambda t: t)
        self._keys = {}
        self.start, self.end = 0.0, duration
        self.edits = []
        self.want_exact = False
        self.cropped = False

    def key(self, t):
        """Последний ключевой кадр не позже t."""
        t = round(t, 4)
        if t not in self._keys:
            self._keys[t] = self._keyframe(t)
        return self._keys[t]

    # --- точность ---
    def forced(self):
        """Обрезка картинки и ускорение без пересжатия невозможны."""
        return self.cropped or any(rate for _, _, rate in self.edits)

    def exact(self):
        return self.want_exact or self.forced()

    def start_at(self):
        """Откуда видео начнётся на самом деле."""
        return self.start if self.exact() or self.start <= 0 else self.key(self.start)

    # --- правки ---
    def apply(self, a, b, rate):
        """rate: 0 удалить, 1 вернуть как было, больше — ускорить."""
        a, b = max(0.0, a), min(self.duration, b)
        if b - a < MIN:
            return False
        rest = []
        for x, y, r in self.edits:
            if y <= a or x >= b:
                rest.append((x, y, r))
                continue
            if a - x >= MIN:
                rest.append((x, a, r))
            if y - b >= MIN:
                rest.append((b, y, r))
        if rate != 1:
            rest.append((a, b, rate))
        self.edits = []
        for x, y, r in sorted(rest):
            if self.edits and self.edits[-1][2] == r and x - self.edits[-1][1] < 0.001:
                self.edits[-1] = (self.edits[-1][0], y, r)
            else:
                self.edits.append((x, y, r))
        return True

    def edit_at(self, t):
        return next((e for e in self.effective() if e[0] <= t < e[1]), None)

    def lost(self, a, b):
        """На сколько меньше удалится кусок (a, b), если не пересжимать."""
        return 0.0 if b >= self.end - 0.001 else min(b - a, b - self.key(b))

    def effective(self):
        """Правки, какими они выйдут: без пересжатия удаление кончается на ключевом кадре."""
        low, out, exact = self.start_at(), [], self.exact()
        for a, b, rate in self.edits:
            if rate == 0 and not exact and b < self.end - 0.001:
                b = self.key(b)
            a, b = max(a, low), min(b, self.end)
            if b - a >= MIN:
                out.append((a, b, rate))
        return out

    def pieces(self):
        """Что останется в готовом видео: [(начало, конец, скорость)]."""
        out, at = [], self.start_at()
        for a, b, rate in self.effective():
            if a - at >= MIN:
                out.append((at, a, 1))
            if rate:
                out.append((a, b, rate))
            at = b
        if self.end - at >= MIN:
            out.append((at, self.end, 1))
        return out

    def length(self):
        return sum((b - a) / rate for a, b, rate in self.pieces())

    # --- отмена ---
    def state(self):
        return self.start, self.end, list(self.edits), self.want_exact

    def restore(self, state):
        self.start, self.end, edits, self.want_exact = state
        self.edits = list(edits)
