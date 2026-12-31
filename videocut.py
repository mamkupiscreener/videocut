import ctypes
import html
import os
import re
import shutil
import sys
import tempfile
import time

from PySide6.QtCore import QProcess, QRectF, QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtNetwork import QNetworkProxyFactory
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QProgressBar, QPushButton, QScrollBar, QSizePolicy, QSlider,
                               QStackedWidget, QVBoxLayout, QWidget)

import cutter
import replay
import theme
import update
import youtube
from cropview import FULL, CropView
from project import MIN, Project
from timeline import Timeline
from workview import WorkView
from ytdialog import YouTubeDialog

VIDEO_FILTER = ("Видео (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.ts *.mts *.m2ts "
                "*.flv *.wmv *.mpg *.mpeg *.3gp);;Все файлы (*)")
SPARE = "videocut_yt_"  # начало имени временных папок с видео для YouTube
HINT = "Проведи мышкой по ленте, чтобы выделить кусок"
# те же клавиши при включённой русской раскладке
RUSSIAN = {"I": "Ш", "O": "Щ", "C": "С", ",": "Б", ".": "Ю", "[": "Х", "]": "Ъ",
           "Ctrl+Z": "Ctrl+Я", "Ctrl+O": "Ctrl+Щ", "Ctrl+S": "Ctrl+Ы"}


def fmt(t):
    ms = max(0, round(t * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def short(t):
    """1:05.3, а для длинных видео 1:02:05.3"""
    tenths = max(0, round(t * 10))
    h, m, s = tenths // 36000, tenths // 600 % 60, tenths // 10 % 60
    return (f"{h}:{m:02}" if h else str(m)) + f":{s:02}.{tenths % 10}"


def clean_name(name):
    """Убирает символы, которые Windows не разрешает в именах файлов."""
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name)


def sweep_spare(folder):
    """Убирает временные видео, которые остались, если программу вырубили посреди загрузки."""
    try:
        with os.scandir(folder) as entries:
            old = [e.path for e in entries if e.name.startswith(SPARE) and e.is_dir()
                   and time.time() - e.stat().st_mtime > 2 * 86400]
    except OSError:
        return
    for path in old:
        shutil.rmtree(path, ignore_errors=True)


def label(text="", role=None):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    return w


class Choice(QComboBox):
    """Список, который не переключается случайно от колеса мыши."""

    def wheelEvent(self, e):
        e.ignore()


def row(*items):
    """Строка из виджетов; None — растяжка, число — отступ."""
    box = QHBoxLayout()
    box.setSpacing(7)
    for item in items:
        if item is None:
            box.addStretch()
        elif isinstance(item, int):
            box.addSpacing(item)
        elif isinstance(item, QWidget):
            box.addWidget(item)
        else:
            box.addLayout(item)
    return box


def card(*rows):
    frame = QFrame()
    frame.setProperty("role", "card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(12, 9, 12, 10)
    box.setSpacing(8)
    for r in rows:
        box.addWidget(r) if isinstance(r, QWidget) else box.addLayout(r)
    return frame


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VideoCut")
        room = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1120, room.width() - 20), min(800, room.height() - 50))
        self.setAcceptDrops(True)
        self.info = None
        self.project = Project()
        self.proc = None
        self.tracks = []
        self.undo = []
        self.src_ext = ""
        self.clean = {}  # ключевые кадры, с которых можно клеить без пересжатия
        self.free_zone = None  # вырезанное место, которое попросили проиграть
        self.at_end = False
        self.work_open = False  # показан экран с кольцом вместо видео
        self.yt_url = ""  # ссылка на последнее залитое видео
        self.shown_job = None  # какая загрузка на нём сейчас
        self.stumbles = []  # когда плеер спотыкался о файл
        self.peek = False  # показан кадр чуть раньше, чем стоит ползунок: на его месте битое
        self.resume = None  # на какое время вернуться, пока файл открывается в плеере заново
        self.gpu = False  # монтирует ли сейчас видеокарта
        self.gpu_note = ""  # почему она не взялась
        self.direct = None  # временная папка, если монтируем сразу для YouTube
        self.uploader = youtube.Uploader(youtube.Account(), self)
        self.settings = QSettings(os.path.join(os.path.dirname(self.uploader.account.path),
                                               "settings.ini"), QSettings.IniFormat)

        self._make_player()
        root = QWidget()
        root.setObjectName("root")
        root.setFocusPolicy(Qt.ClickFocus)  # клик мимо строки возвращает горячие клавиши
        box = QVBoxLayout(root)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(8)
        box.addLayout(self._make_top())
        box.addWidget(self.screen, 1)
        box.addLayout(self._make_transport())
        box.addWidget(self.timeline)
        box.addWidget(self.scroll)
        cards = QHBoxLayout()
        cards.setSpacing(8)
        cards.addWidget(self._make_piece_card(), 3)
        cards.addWidget(self._make_picture_card(), 2)
        box.addLayout(cards)
        box.addWidget(self._make_save_card())
        box.addWidget(self.status)
        self.setCentralWidget(root)
        root.setFocus()
        self._make_shortcuts()
        theme.dark_title(self)
        self.on_yt_changed()
        self.refresh()

    # --- сборка окна ---
    def button(self, text, slot, tip="", role=None, icon=None):
        b = QPushButton(text)
        b.setFocusPolicy(Qt.NoFocus)  # чтобы пробел всегда был «играть/пауза»
        b.setToolTip(tip)
        if role:
            b.setProperty("role", role)
        if icon:
            b.setIcon(theme.icon(icon))
            b.setIconSize(QSize(20, 20))
        b.clicked.connect(lambda: (self.centralWidget().setFocus(), slot()))
        return b

    def _make_player(self):
        self.video = QVideoWidget()
        self.crop_view = CropView()
        self.crop_view.changed.connect(self.on_crop)
        self.crop_view.dropped.connect(self.on_crop_dropped)
        self.video.videoSink().videoFrameChanged.connect(self.crop_view.set_frame)
        self.empty = QWidget()
        big = label("Перетащи видео сюда", "title")
        big.setStyleSheet("font-size: 22px;")
        sub = label("или нажми «Открыть»", "dim")
        self.empty_btn = self.button("Открыть видео", self.open_dialog, "Ctrl+O", "main")
        hole = QVBoxLayout(self.empty)
        hole.addStretch()
        for w in (big, sub, self.empty_btn):
            hole.addWidget(w, 0, Qt.AlignCenter)
            hole.addSpacing(6)
        hole.addStretch()
        self.screen = QStackedWidget()
        self.screen.setMinimumHeight(200)
        self.screen.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.cancel_btn = self.button("Отмена", self.cancel_work)
        self.hide_btn = self.button("Свернуть", self.close_work,
                                    "Загрузка продолжится, а ты можешь монтировать дальше")
        self.copy_btn = self.button("Скопировать ссылку", self.copy_link, role="main")
        self.copy_timer = QTimer(self)  # надпись «Скопировано» повисит и вернётся
        self.copy_timer.setSingleShot(True)
        self.copy_timer.setInterval(2000)
        self.copy_timer.timeout.connect(lambda: self.copied("Скопировать ссылку"))
        self.work = WorkView(self.copy_btn, self.cancel_btn, self.hide_btn)
        for w in (self.empty, self.video, self.crop_view, self.work):
            self.screen.addWidget(w)

        self.player = QMediaPlayer(self)
        self.sound = QAudioOutput(self)
        # При смене звуковой дорожки поток плеера отключается от этих объектов, и PySide в первый
        # раз берёт для этого GIL. Если окно в тот же миг меняет громкость, программа зависает
        # намертво. Отключаемся разок заранее: ответ запоминается, и GIL больше не нужен.
        for signal in (self.sound.volumeChanged, self.player.positionChanged):
            signal.disconnect(signal.connect(lambda *_: None))
        self.player.setAudioOutput(self.sound)
        self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self.on_position)
        self.player.mediaStatusChanged.connect(self.on_media)
        self.player.playbackStateChanged.connect(self.on_state)
        self.player.errorOccurred.connect(self.on_player_error)
        self.ticker = QTimer(self)
        self.ticker.setInterval(15)
        self.ticker.timeout.connect(self.on_tick)

        self.timeline = Timeline()
        self.timeline.seeked.connect(self.seek)
        self.timeline.startDropped.connect(self.set_start)
        self.timeline.endDropped.connect(self.set_end)
        self.timeline.selected.connect(self.refresh)
        self.timeline.viewChanged.connect(self.on_view)
        self.scroll = QScrollBar(Qt.Horizontal)
        self.scroll.valueChanged.connect(lambda v: self.timeline.set_view(v / 1000))
        self.scroll.hide()
        self.status = label("", "dim")
        self.status.setWordWrap(True)

    def _make_top(self):
        self.open_btn = self.button("Открыть", self.open_dialog, "Ctrl+O")
        self.replay_btn = self.button("Последний повтор", self.open_replay,
                                      "Открыть самый свежий мгновенный повтор NVIDIA")
        self.file_label = label("", "title")
        self.file_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.undo_btn = self.button("Отменить", self.undo_last, "Вернуть последнее действие (Ctrl+Z)",
                                    icon="undo")
        self.reset_btn = self.button("Сбросить всё", self.reset, "Убрать все правки и начать заново")
        self.updater = update.Updater(self)
        self.update_btn = self.button("Обновить", self.update_app,
                                      f"Проверить, нет ли новой версии. Сейчас стоит {update.VERSION}")
        self.updater.progress.connect(lambda n: self.update_btn.setText(f"Качаю {n}%"))
        self.updater.ready.connect(self.on_update_ready)
        self.updater.latest.connect(lambda: self.on_update_end(
            f"У тебя самая свежая версия, {self.updater.version}"))
        self.updater.failed.connect(self.on_update_end)
        top = row(self.open_btn, self.replay_btn, 6)
        top.addWidget(self.file_label, 1)
        top.addWidget(self.undo_btn)
        top.addWidget(self.reset_btn)
        top.addWidget(self.update_btn)
        return top

    def _make_transport(self):
        self.play_btn = self.button("", self.toggle, "Играть или пауза (пробел)", "play", "play")
        self.play_btn.setFixedSize(40, 40)
        self.play_btn.setIconSize(QSize(24, 24))
        self.time = label(role="time")
        self.time.setMinimumWidth(230)
        side = QWidget()
        side.setFixedWidth(230)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setFocusPolicy(Qt.NoFocus)
        self.volume.setFixedWidth(110)
        self.volume.setRange(0, 100)
        self.volume.valueChanged.connect(lambda v: self.sound.setVolume(v / 100))
        self.volume.setValue(70)
        speaker = QLabel()
        speaker.setPixmap(theme.pixmap("sound", theme.DIM, 20))
        right = QHBoxLayout(side)
        right.setContentsMargins(0, 0, 0, 0)
        right.addStretch()
        right.addWidget(speaker)
        right.addWidget(self.volume)
        self.move_btns = [
            self.button("", lambda: self.jump_key(-1), "Предыдущий ключевой кадр (Ctrl+←)", "flat", "prev"),
            self.button("", lambda: self.frame(-1), "Кадр назад (запятая)", "flat", "back"),
            self.play_btn,
            self.button("", lambda: self.frame(1), "Кадр вперёд (точка)", "flat", "forward"),
            self.button("", lambda: self.jump_key(1), "Следующий ключевой кадр (Ctrl+→)", "flat", "next")]
        return row(self.time, None, *self.move_btns, None, side)

    def _make_piece_card(self):
        self.sel_label = label(HINT, "dim")
        self.del_btn = self.button("Удалить", lambda: self.edit(0), "Вырезать выделенное (Delete)", "danger")
        self.speed_btns = [self.button(f"×{k}", lambda k=k: self.edit(k),
                                       f"Ускорить выделенное в {k} раза (клавиша {k})".replace(
                                           "5 раза", "5 раз"), "speed") for k in (2, 3, 4, 5)]
        self.normal_btn = self.button("Вернуть", lambda: self.edit(1),
                                      "Вернуть выделенному обычную скорость или отменить удаление (1)")
        self.only_btn = self.button("Оставить только его", self.keep_only,
                                    "Всё, кроме выделенного, отрезать")
        self.start_btn = self.button("Начать видео отсюда", lambda: self.set_start(self.timeline.pos),
                                     "Отрезать всё до белой черты (I)")
        self.end_btn = self.button("Закончить здесь", lambda: self.set_end(self.timeline.pos),
                                   "Отрезать всё после белой черты (O)")
        return card(row(label("Выделенный кусок", "title"), 6, self.sel_label, None),
                    row(self.del_btn, 4, *self.speed_btns, 4, self.normal_btn, self.only_btn, None),
                    row(self.start_btn, self.end_btn, None))

    def _make_picture_card(self):
        self.crop_btn = self.button("Обрезать картинку", self.toggle_crop,
                                    "Тяни рамку за края и углы. Нажми ещё раз, чтобы увидеть результат (C)")
        self.crop_btn.setCheckable(True)
        self.ratio = QComboBox()
        self.ratio.setFocusPolicy(Qt.NoFocus)
        self.ratio.setToolTip("Формат кадра")
        for name, value in (("Любой формат", None), ("16:9", 16 / 9), ("9:16 (вертикальное)", 9 / 16),
                            ("1:1 (квадрат)", 1.0), ("4:5", 4 / 5), ("4:3", 4 / 3)):
            self.ratio.addItem(name, value)
        self.ratio.activated.connect(self.on_ratio)
        self.full_btn = self.button("Весь кадр", self.clear_crop, "Убрать обрезку картинки")
        self.crop_info = label("", "dim")
        self.audio_box = QGridLayout()
        self.audio_box.setHorizontalSpacing(12)
        sound = row(label("Звук:"), 2, self.audio_box, None)
        return card(row(label("Картинка и звук", "title"), 6, self.crop_info, None),
                    row(self.crop_btn, self.ratio, self.full_btn, None), sound)

    def _make_save_card(self):
        self.name = QLineEdit()
        self.name.setPlaceholderText("Название нового видео")
        self.name.setMaxLength(150)
        self.name.setFocusPolicy(Qt.ClickFocus)
        self.name.textEdited.connect(self.on_name)
        self.name.returnPressed.connect(lambda: self.centralWidget().setFocus())
        self.ext = label("", "dim")
        self.save_btn = self.button("Сохранить", self.save, "Ctrl+S. Ляжет рядом с исходником", "main")
        self.save_as_btn = self.button("Сохранить в…", self.save_as, "Выбрать папку")
        self.now_btn = self.button("Сразу на YouTube", self.upload_now,
                                   "Смонтировать и выложить на твой канал. Кто увидит, решает список «Доступ».\n"
                                   "На компьютере готовый файл не останется", "tube")
        self.exact_check = QCheckBox("Точно по кадру")
        self.exact_check.setFocusPolicy(Qt.NoFocus)
        self.exact_check.setToolTip(
            "Включено: режет ровно там, где отметил, но видео пересжимается в высоком качестве и\n"
            "сохраняется дольше. Выключено: быстро и без потерь, но место реза сдвигается к\n"
            "ближайшему ключевому кадру. Ускорение и обрезка картинки без пересжатия невозможны.")
        self.exact_check.clicked.connect(self.on_exact)
        self.result = label("", "dim")

        self.yt_check = QCheckBox("После сохранения залить и на YouTube")
        self.yt_check.setFocusPolicy(Qt.NoFocus)
        self.yt_check.setToolTip("Файл останется на компьютере и сам загрузится на твой канал.\n"
                                 "Кто его там увидит, решает список «Доступ»")
        self.yt_check.setChecked(self.uploader.account.signed_in
                                 and bool(self.uploader.account.data.get("auto")))
        self.yt_check.clicked.connect(self.on_yt_check)
        self.access = Choice()
        self.access.setFocusPolicy(Qt.NoFocus)
        self.access.setToolTip("Кто увидит видео на YouTube. «По ссылке»: в поиске и на канале его нет,\n"
                               "но откроет любой, у кого есть ссылка")
        self.access.addItem("Доступ: только я", "private")
        self.access.addItem("Доступ: по ссылке", "unlisted")
        self.access.setCurrentIndex(max(0, self.access.findData(self.settings.value("access", ""))))
        self.access.activated.connect(
            lambda: self.settings.setValue("access", self.access.currentData()))
        self.yt_btn = self.button("Настроить YouTube…", self.setup_youtube)
        self.yt_progress = QProgressBar()
        self.yt_progress.setFixedWidth(160)
        self.yt_cancel = self.button("Отменить загрузку", self.cancel_upload)
        self.yt_copy = self.button("Скопировать ссылку", self.copy_link)
        self.yt_copy.setVisible(False)
        self.yt_label = QLabel()
        self.yt_label.setOpenExternalLinks(True)
        self.yt_label.setTextFormat(Qt.RichText)
        self.yt_label.setWordWrap(True)
        self.uploader.changed.connect(self.on_yt_changed)
        self.uploader.progress.connect(self.on_yt_progress)
        self.uploader.part.connect(lambda part: self.proc or self.work.advance(part))
        self.uploader.message.connect(self.on_yt_message)
        self.uploader.done.connect(self.on_yt_done)
        self.uploader.failed.connect(self.on_yt_failed)
        self.uploader.signed.connect(self.on_yt_signed)

        names = row(label("Название:"))
        names.addWidget(self.name, 1)
        for w in (self.ext, self.save_btn, self.save_as_btn, self.now_btn):
            names.addWidget(w)
        self.yt_row = QWidget()
        up = QHBoxLayout(self.yt_row)
        up.setContentsMargins(0, 0, 0, 0)
        up.addWidget(self.yt_label, 1)
        up.addWidget(self.yt_progress)
        up.addWidget(self.yt_copy)
        up.addWidget(self.yt_cancel)
        return card(names, row(self.exact_check, 14, self.yt_check, self.access, self.yt_btn, None,
                                self.result),
                    self.yt_row)

    def _make_shortcuts(self):
        now = self.timeline
        for key, slot in {
            "Ctrl+O": self.open_dialog, "Ctrl+S": self.save, "Ctrl+Z": self.undo_last,
            "Space": self.toggle, "Delete": lambda: self.edit(0), "Esc": self.unselect,
            "I": lambda: self.set_start(now.pos), "O": lambda: self.set_end(now.pos),
            "[": lambda: self.select_edge(0), "]": lambda: self.select_edge(1),
            "C": self.crop_btn.click,
            **{str(k): lambda k=k: self.edit(k) for k in (1, 2, 3, 4, 5)},
            "Left": lambda: self.step(-1), "Right": lambda: self.step(1),
            ",": lambda: self.frame(-1), ".": lambda: self.frame(1),
            "Ctrl+Left": lambda: self.jump_key(-1), "Ctrl+Right": lambda: self.jump_key(1),
        }.items():
            shortcut = QShortcut(self)
            shortcut.setKeys([QKeySequence(k) for k in (key, RUSSIAN.get(key)) if k])
            shortcut.activated.connect(slot)
            shortcut.activatedAmbiguously.connect(slot)

    # --- открытие ---
    def open_dialog(self):
        if self.proc:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Открыть видео", "", VIDEO_FILTER)
        if path:
            self.load(path)

    def open_replay(self, quiet=False, waits=20):
        """Последний повтор NVIDIA. Если он ещё записывается на диск, немного ждёт."""
        if self.proc:
            return
        path = replay.latest(self.settings.value("replays", ""))
        if not path:
            if not quiet:
                self.status.setText("Не нашёл мгновенных повторов NVIDIA. Открой любой из них "
                                    "через «Открыть», и я запомню папку")
            return
        if self.info and os.path.samefile(path, self.info.path):
            self.status.setText("Последний повтор уже открыт, новее пока нет")
            return
        saved = os.path.getmtime(path)
        try:
            cutter.probe(path)
        except Exception as e:
            if waits and time.time() - saved < 120:
                self.status.setText("Последний повтор ещё записывается, жду…")
                now = self.info  # если за это время откроют другое видео, не мешаем
                QTimer.singleShot(1000, lambda: self.info is now and self.open_replay(quiet, waits - 1))
            else:
                self.status.setText(f"Последний повтор не открылся: {os.path.basename(path)}, {e}")
            return
        self.load(path)
        self.status.setText("Открыл последний повтор, он сохранён "
                            + time.strftime("%d.%m в %H:%M", time.localtime(saved)))

    def load(self, path):
        if self.proc:
            return
        try:
            info = cutter.probe(path)
        except Exception as e:
            QMessageBox.warning(self, "Не открылось", f"{os.path.basename(path)}\n{e}")
            return
        self.info = info
        self.work_open = False
        self.stumbles, self.resume, self.peek = [], None, False
        if replay.is_replay(path):
            self.settings.setValue("replays", os.path.dirname(os.path.dirname(os.path.abspath(path))))
        self.project = Project(info.duration, self.keyframe)
        self.undo.clear()
        self.clean.clear()
        self.free_zone, self.at_end = None, False
        self.timeline.open(self.project, path)
        while self.audio_box.count():
            self.audio_box.takeAt(0).widget().deleteLater()
        self.tracks = []
        for i, name in enumerate(info.audio):
            cb = QCheckBox(name if len(name) < 30 else name[:28] + "…")
            cb.setToolTip(name)
            cb.setChecked(True)
            cb.setFocusPolicy(Qt.NoFocus)
            cb.toggled.connect(self.apply_audio)
            self.tracks.append(cb)
            self.audio_box.addWidget(cb, i // 2, i % 2)
        if not info.audio:
            self.audio_box.addWidget(label("в файле его и так нет", "dim"), 0, 0)
        name = os.path.basename(path)
        self.setWindowTitle(f"{name} — VideoCut")
        self.file_label.setText(name)
        base, self.src_ext = os.path.splitext(name)
        self.name.setText(f"{base}_cut")
        view = self.crop_view
        view.image, view.crop, view.ratio = None, QRectF(FULL), None
        self.ratio.setCurrentIndex(0)
        self.crop_btn.setChecked(False)
        self.show_crop()
        self.status.setText("")
        self.player.setPlaybackRate(1)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.pause()
        self.refresh()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        path = e.mimeData().urls()[0].toLocalFile()
        if path:
            self.load(path)

    # --- плеер ---
    def on_media(self, status):
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            self.apply_audio()
            if self.resume is not None:
                self.timeline.pos, self.resume = self.resume, None
                self.player.setPosition(round(self.timeline.pos * 1000))
        elif status == QMediaPlayer.EndOfMedia:
            self.at_end = True
            self.timeline.pos = self.info.duration
            QTimer.singleShot(0, self.rest_at_end)
        elif status == QMediaPlayer.InvalidMedia:
            self.resume = None

    def on_player_error(self, _, message):
        """Повторы бывают с битыми местами: плеер на них давится и может показать черноту."""
        now = time.monotonic()
        self.stumbles = [t for t in self.stumbles if now - t < 10] + [now]
        if len(self.stumbles) == 1:
            QTimer.singleShot(300, self.redraw)
        elif len(self.stumbles) == 2:
            QTimer.singleShot(300, self.reopen)
        elif not self.proc:
            self.status.setText(f"Плеер спотыкается об это видео ({self.info.codec if self.info else '?'}): "
                                f"{message}. На сохранение это не влияет")

    def show_at(self, t):
        """Перематывает плеер. На самом краю кадра уже нет, поэтому показываем последний."""
        self.player.setPosition(round(max(0, min(t, self.info.duration - 1.5 / self.info.fps)) * 1000))

    def redraw(self, back=0.0):
        """Просит плеер заново показать кадр, на котором он стоит, или целый кадр чуть раньше."""
        if self.info and self.resume is None and self.player.playbackState() != QMediaPlayer.PlayingState:
            self.peek = True  # ползунок пусть стоит, где стоял
            if self.player.playbackState() == QMediaPlayer.StoppedState:
                self.player.pause()  # прыгает в начало
            self.show_at(self.timeline.pos - back)
            self.peek = back > 0
            if back < 4:
                QTimer.singleShot(1500, lambda: self.check_picture(back))

    def check_picture(self, back):
        if (self.screen.currentWidget() is self.video
                and not self.video.videoSink().videoFrame().isValid()):
            self.redraw(back * 2 or 0.5)

    def rest_at_end(self):
        """Доиграв файл, плеер гасит картинку. Возвращаем последний кадр."""
        if self.at_end and self.player.playbackState() == QMediaPlayer.StoppedState:
            self.redraw()

    def reopen(self):
        """Открывает тот же файл в плеере заново, на том же месте."""
        if not self.info or self.resume is not None:
            return
        pos = self.timeline.pos
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        self.player.setSource(QUrl())  # при этом плеер ещё раз сообщает о старом файле
        self.timeline.pos = self.resume = pos
        self.player.setSource(QUrl.fromLocalFile(self.info.path))
        if playing:
            self.player.play()
        else:
            self.player.pause()

    def on_state(self, state):
        playing = state == QMediaPlayer.PlayingState
        self.play_btn.setIcon(theme.icon("pause" if playing else "play", "white"))
        if playing:
            self.ticker.start()
        else:
            self.ticker.stop()

    def on_position(self, ms):
        if (not self.timeline.drag and self.resume is None and not self.peek
                and self.player.playbackState() != QMediaPlayer.PlayingState):
            if not self.info or abs(ms / 1000 - self.timeline.pos) > 2 / self.info.fps:
                self.timeline.pos = min(ms / 1000, self.timeline.duration)
            self.refresh_time()

    def zone(self, t):
        """(кусок, скорость) под временем t; скорость 0 — вырезано."""
        at = 0.0
        for a, b, rate in self.project.pieces():
            if t < a - 0.04:  # плеер считает в целых миллисекундах, поэтому с допуском
                return (at, a), 0
            if t < b:
                return (a, b), rate
            at = b
        return (at, self.project.duration + 1), 0

    def on_tick(self):
        """При проигрывании пропускает вырезанное и ускоряет ускоренное."""
        if (self.timeline.drag or self.resume is not None
                or self.player.playbackState() != QMediaPlayer.PlayingState):
            return
        t = self.player.position() / 1000
        place, rate = self.zone(t)
        if rate == 0 and place != self.free_zone:
            later = [a for a, _, _ in self.project.pieces() if a >= place[1] - 0.001]
            if later:
                t = later[0]
                self.player.setPosition(round(t * 1000))
            else:
                self.player.pause()
                self.at_end = True
                t = min(t, place[0])
        elif rate:
            self.free_zone = None
        if self.player.playbackRate() != (rate or 1):
            self.player.setPlaybackRate(rate or 1)
        self.timeline.pos = min(t, self.project.duration)
        self.timeline.follow()
        self.refresh_time()

    def chosen(self):
        return [i for i, cb in enumerate(self.tracks) if cb.isChecked()]

    def apply_audio(self):
        chosen = self.chosen()
        self.sound.setMuted(not chosen)
        if chosen and self.player.activeAudioTrack() != chosen[0]:
            self.player.setActiveAudioTrack(chosen[0])

    def toggle(self):
        if not self.info or self.proc:
            return
        self.close_work()
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            return
        if self.at_end and self.project.pieces():  # доиграли до конца, начинаем сначала
            self.seek(self.project.pieces()[0][0])
        elif self.peek:
            self.seek(self.timeline.pos)
        place, rate = self.zone(self.timeline.pos)
        self.free_zone = place if rate == 0 else None  # вырезанное можно проиграть, встав в него
        self.player.play()

    def seek(self, t):
        if self.info and not self.proc:
            self.close_work()
            self.at_end = self.peek = False
            self.timeline.pos = min(max(0.0, t), self.info.duration)
            place, rate = self.zone(self.timeline.pos)
            self.free_zone = place if rate == 0 else None
            self.show_at(self.timeline.pos)
            self.refresh_time()

    def step(self, dt):
        self.seek(self.timeline.pos + dt)

    def frame(self, n):
        if self.info:
            self.player.pause()
            self.step(n / self.info.fps)

    def keyframe(self, t):
        return cutter.keyframes_around(self.info.path, t)[0]

    def jump_key(self, direction):
        if not self.info:
            return
        pos = self.timeline.pos
        try:
            k = (cutter.keyframes_around(self.info.path, pos)[1] if direction > 0
                 else self.keyframe(max(0, pos - 0.05)))
        except Exception as e:
            self.status.setText(f"Не удалось прочитать ключевые кадры: {e}")
            return
        if k is not None:
            self.seek(k)

    def on_view(self):
        tl = self.timeline
        self.scroll.blockSignals(True)
        self.scroll.setRange(0, round((tl.duration - tl.view_span) * 1000))
        self.scroll.setPageStep(max(1, round(tl.view_span * 1000)))
        self.scroll.setSingleStep(max(1, round(tl.view_span * 100)))
        self.scroll.setValue(round(tl.view_from * 1000))
        self.scroll.blockSignals(False)
        self.scroll.setVisible(tl.zoomed())

    # --- правки ---
    def snapshot(self):
        view = self.crop_view
        return self.project.state(), QRectF(view.crop), view.ratio, self.ratio.currentIndex()

    def remember(self, before):
        if not self.undo or self.undo[-1] != before:
            self.undo.append(before)
            del self.undo[:-100]

    def put_back(self, state):
        view = self.crop_view
        project, view.crop, view.ratio, index = state
        self.project.restore(project)
        self.project.cropped = self.cropped()
        self.ratio.setCurrentIndex(index)

    def undo_last(self):
        if self.undo and not self.proc:
            self.close_work()
            self.put_back(self.undo.pop())
            self.timeline.sel = None
            self.status.setText("Отменил")
            self.show_crop()

    def change(self, action, note=""):
        """Выполняет правку, если после неё от видео хоть что-то останется."""
        if not self.info or self.proc:
            return False
        self.close_work()
        before = self.snapshot()
        try:
            text = action()
            if not self.project.pieces():
                raise ValueError("Так от видео ничего не останется")
        except Exception as e:
            self.put_back(before)
            self.status.setText(str(e))
            self.refresh()
            return False
        if self.snapshot() != before:
            self.remember(before)
        self.status.setText(text or note)
        self.refresh()
        return True

    def joinable(self, t):
        key = self.project.key(t)
        if key not in self.clean:
            self.clean[key] = cutter.clean_join(self.info.path, key)
        return self.clean[key]

    def bad_cut(self, limit):
        """Удаление, которое без пересжатия выйдет слишком неточным или с браком на стыке."""
        p = self.project
        for a, b, rate in p.edits:
            if rate == 0 and a < p.end and p.start_at() < b < p.end - 0.001:
                if p.lost(a, b) > min(limit, b - a - MIN):
                    return "без этого кусок нельзя удалить целиком: резать можно только по ключевым кадрам"
                if not self.joinable(b):
                    return "у этого видео без пересжатия на стыке будут битые кадры"
        return ""

    def edit(self, rate):
        sel = self.timeline.sel
        if not sel:
            if self.info:
                self.status.setText(HINT)
            return

        def action():
            p = self.project
            if not p.apply(*sel, rate):
                raise ValueError("Слишком короткий кусок")
            if rate == 0 and not p.exact():
                reason = self.bad_cut(0.3)
                if reason:
                    p.want_exact = True
                    return f"Удалил. Включил «Точно по кадру», {reason}"
            size = short(sel[1] - sel[0])
            if rate > 1:
                return f"Ускорил в {rate} раз{'а' if rate < 5 else ''}: было {size}, " \
                       f"станет {short((sel[1] - sel[0]) / rate)}"
            return f"Удалил кусок {size}" if rate == 0 else "Вернул как было"
        if self.change(action) and rate == 0:
            self.timeline.sel = None
            self.refresh()

    def keep_only(self):
        sel = self.timeline.sel
        if not sel:
            return

        def action():
            if sel[1] - sel[0] < MIN:
                raise ValueError("Слишком короткий кусок")
            self.project.start, self.project.end = sel
            return self.shift_note(sel[0])
        if self.change(action):
            self.timeline.sel = None
            self.seek(self.project.start_at())
            self.refresh()

    def select_edge(self, side):
        """Край выделения на белую черту: клавиши [ и ]."""
        if not self.info:
            return
        tl = self.timeline
        a, b = tl.sel or (tl.pos, self.project.end if side == 0 else tl.pos)
        if side == 0:
            a, b = tl.pos, b if b > tl.pos else self.project.end
        else:
            a, b = a if a < tl.pos else self.project.start_at(), tl.pos
        if b - a >= MIN:
            tl.sel = (a, b)
        self.refresh()

    def unselect(self):
        self.timeline.sel = None
        self.refresh()

    def shift_note(self, t):
        shift = t - self.project.start_at()
        return (f"Начало сдвинуто на {shift:.2f} с левее, к ключевому кадру. "
                "Нужно ровно здесь — включи «Точно по кадру»") if shift > 0.04 else ""

    def set_start(self, t):
        def action():
            p = self.project
            p.start = t
            if p.end <= p.start_at() + MIN:
                p.end = p.duration
            return self.shift_note(t)
        if self.change(action):
            self.seek(self.project.start_at())

    def set_end(self, t):
        def action():
            if t <= self.project.start_at() + MIN:
                raise ValueError("Конец должен быть позже начала")
            self.project.end = t
        self.change(action)

    def on_exact(self, on):
        def action():
            self.project.want_exact = on
            if on:
                return "Режу точно по кадрам, видео пересожмётся в высоком качестве"
            reason = self.bad_cut(1e9)
            if reason:
                self.project.want_exact = True
                return f"Точную резку не выключить: {reason}"
            return "Без потерь: места реза сдвинулись к ключевым кадрам"
        self.change(action)

    def reset(self):
        def action():
            p = self.project
            p.start, p.end, p.edits, p.want_exact = 0.0, p.duration, [], False
            self.drop_crop()
            self.timeline.sel = None
        if self.change(action, "Все правки убраны, вернуть можно через «Отменить»"):
            self.show_crop()

    # --- кадрирование ---
    def cropped(self):
        return not self.crop_view.is_full()

    def toggle_crop(self):
        self.work_open = self.work_open and self.proc is not None
        self.show_crop()

    def show_crop(self):
        """Ход работы, рамка, предпросмотр обрезанного или обычный плеер, если обрезки нет."""
        view = self.crop_view
        view.editing = self.crop_btn.isChecked()
        page = (self.empty if not self.info else self.work if self.work_open else view
                if view.editing or self.cropped() else self.video)
        if page is self.video and self.screen.currentWidget() is not page:
            QTimer.singleShot(0, self.redraw)  # после возвращения кадр может не нарисоваться сам
        self.screen.setCurrentWidget(page)
        view.set_frame(self.video.videoSink().videoFrame())
        view.update()
        self.refresh()

    def on_ratio(self):
        self.close_work()
        before = self.snapshot()[:3] + (0,)
        if not self.crop_btn.isChecked():
            self.crop_btn.setChecked(True)
            self.show_crop()
        self.crop_view.set_ratio(self.ratio.currentData())
        self.remember(before)
        self.refresh()

    def on_crop(self):
        self.project.cropped = self.cropped()
        self.status.setText("Обрезка картинки пересжимает видео (в высоком качестве), "
                            "поэтому сохранение займёт время" if self.cropped() else "")
        self.refresh()

    def on_crop_dropped(self, old):
        project, _, *rest = self.snapshot()
        self.remember((project, QRectF(old), *rest))
        self.refresh()

    def drop_crop(self):
        view = self.crop_view
        view.crop, view.ratio = QRectF(FULL), None
        self.ratio.setCurrentIndex(0)
        self.crop_btn.setChecked(False)
        self.project.cropped = False

    def clear_crop(self):
        if self.change(self.drop_crop):
            self.show_crop()

    # --- состояние окна ---
    def refresh_time(self):
        self.time.setText(f"{fmt(self.timeline.pos)} / {short(self.timeline.duration)}")
        self.timeline.update()

    def refresh(self):
        ready, busy, p = self.info is not None, self.proc is not None, self.project
        p.cropped = ready and self.cropped()
        exact, sel, view = p.exact(), self.timeline.sel, self.crop_view
        self.refresh_time()
        self.exact_check.setChecked(exact)
        self.ext.setText((cutter.exact_ext(self.src_ext) if exact else self.src_ext) if ready else "")
        self.sel_label.setText(f"{short(sel[0])} – {short(sel[1])}, длина {short(sel[1] - sel[0])}"
                               if sel else HINT)
        if ready:
            self.result.setText(f"Получится {short(p.length())} из {short(p.duration)}")
        if ready and view.image and self.cropped():
            w, h = (int(size * part / 2 + 0.01) * 2 for size, part in
                    ((view.image.width(), view.crop.width()), (view.image.height(), view.crop.height())))
            self.crop_info.setText(f"{view.image.width()}×{view.image.height()} → {w}×{h}")
        else:
            self.crop_info.setText("")
        free = ready and not busy
        for w in self.tracks + self.move_btns + [
                view, self.crop_btn, self.ratio, self.full_btn, self.timeline, self.name,
                self.save_btn, self.save_as_btn, self.now_btn, self.start_btn, self.end_btn, self.reset_btn]:
            w.setEnabled(free)
        for w in [self.del_btn, self.normal_btn, self.only_btn] + self.speed_btns:
            w.setEnabled(free and sel is not None)
        self.exact_check.setEnabled(free and not p.forced())
        self.access.setEnabled(not busy)
        self.undo_btn.setEnabled(free and bool(self.undo))
        self.open_btn.setEnabled(not busy)
        self.replay_btn.setEnabled(not busy)
        self.show_yt_row()

    # --- экран «идёт работа» ---
    def open_work(self, title, step="", can_hide=True):
        self.work_open = True
        self.work.start(title, step)
        self.copy_btn.setVisible(False)
        self.cancel_btn.setVisible(True)
        self.hide_btn.setVisible(can_hide)
        self.hide_btn.setText("Свернуть")
        self.show_crop()

    def close_work(self):
        if self.work_open and not self.proc:
            self.work_open = False
            self.show_crop()

    def cancel_work(self):
        if self.proc:
            self.cancel()
        else:
            self.cancel_upload()

    # --- YouTube ---
    def setup_youtube(self):
        YouTubeDialog(self.uploader, self).exec()
        return self.uploader.account.signed_in

    def on_yt_check(self, on):
        if on and not self.uploader.account.signed_in and not self.setup_youtube():
            self.yt_check.setChecked(False)
            return
        try:
            self.uploader.account.set(auto=on)
        except OSError:
            pass  # не запомнится до следующего запуска, и ладно

    def on_yt_changed(self):
        up = self.uploader
        self.yt_progress.setVisible(up.job is not None)
        self.yt_cancel.setVisible(up.busy())
        if not up.busy() and "<a" not in self.yt_label.text():
            self.yt_say("")
        if up.job is None:
            self.shown_job = None
        self.show_yt_row()

    def show_yt_row(self):
        """Строка загрузки внизу нужна, пока большой экран свёрнут."""
        self.yt_row.setVisible(not self.work_open
                               and (self.uploader.busy() or bool(self.yt_label.text())))

    def yt_say(self, text):
        self.yt_label.setText(text)
        self.yt_copy.setVisible("<a" in text)

    def copy_link(self):
        QApplication.clipboard().setText(self.yt_url)
        self.copied("Скопировано")
        self.copy_timer.start()

    def copied(self, text):
        for button in (self.copy_btn, self.yt_copy):
            button.setText(text)

    def on_yt_message(self, text):
        self.yt_say(text)
        if self.work_open and not self.proc:
            self.work.say(text[:1].lower() + text[1:])

    def on_yt_progress(self, title, percent):
        if self.shown_job is not self.uploader.job:
            self.shown_job = self.uploader.job
            if self.work_open and not self.proc:
                self.open_work("Выкладываю на YouTube", "Шаг 2 из 2")
        self.yt_progress.setValue(percent)
        more = f" (ещё в очереди: {len(self.uploader.queue)})" if self.uploader.queue else ""
        self.yt_say(f"Гружу на YouTube: {html.escape(title)}{more}")

    def on_yt_done(self, title, url, channel, privacy, asked):
        where = f" на канал «{html.escape(channel)}»" if channel else ""
        self.yt_url = url
        self.copied("Скопировать ссылку")
        link = f'<a href="{url}">{html.escape(title)}</a>'
        who = {"private": "Доступ только для тебя",
               "unlisted": "Доступ по ссылке: откроет любой, у кого она есть"}.get(privacy, "")
        self.yt_say(f"Залито{where}: {link}" + (". Доступ по ссылке" if privacy == "unlisted" else ""))
        self.status.setText("")  # там было «программу пока не закрывай»
        if self.work_open and not self.proc and not self.uploader.queue:
            self.open_work("Готово, видео на YouTube")
            self.work.finish("Готово, видео на YouTube", f"{link}<br>{who}" if who else link)
            self.copy_btn.setVisible(True)
            self.cancel_btn.setVisible(False)
            self.hide_btn.setText("Вернуться к видео")
        self.show_yt_row()
        if asked == "unlisted" and privacy == "private":
            QMessageBox.warning(self, "YouTube закрыл видео", "Просили доступ по ссылке, но YouTube "
                                "оставил видео закрытым, пока оно откроется только у тебя. "
                                f"Попробуй поменять доступ в YouTube Студии: {url}")
        elif privacy != asked:
            want = "доступно по ссылке" if asked == "unlisted" else "доступно только тебе"
            QMessageBox.warning(self, "Проверь доступ", f"YouTube не подтвердил, что видео {want} "
                                f"(ответ: {privacy or 'пусто'}). Проверь его в Студии: {url}")

    def on_yt_failed(self, title, reason, path, folder, privacy):
        self.yt_say("")
        self.on_yt_changed()
        self.close_work()
        if not folder:
            QMessageBox.warning(self, "Не загрузилось на YouTube",
                                f"{title}\n{reason}\n\nСам файл сохранён на компьютере.")
            return
        while True:
            choice = self.ask_failed(title, reason)
            if choice == "again":
                self.begin_upload(path, title, folder, privacy)
                return
            if choice == "keep":
                start = os.path.dirname(self.info.path) if self.info else ""
                ext = os.path.splitext(path)[1]
                out, _ = QFileDialog.getSaveFileName(
                    self, "Сохранить", os.path.join(start, title + ext), f"Видео (*{ext})")
                if not out:
                    continue
                try:
                    shutil.move(path, out)
                except OSError as e:
                    reason = f"Не сохранилось: {e}"
                    continue
                self.status.setText(f"Готово: {out}")
            shutil.rmtree(folder, ignore_errors=True)
            return

    def ask_failed(self, title, reason):
        """Что делать с видео, которое не выложилось и лежит только во временной папке."""
        box = QMessageBox(QMessageBox.Warning, "Не выложилось на YouTube",
                          f"{title}\n{reason}\n\nСмонтированное видео пока цело. Что с ним сделать?",
                          parent=self)
        buttons = {box.addButton("Попробовать ещё раз", QMessageBox.AcceptRole): "again",
                   box.addButton("Сохранить на компьютер", QMessageBox.ActionRole): "keep",
                   box.addButton("Удалить", QMessageBox.DestructiveRole): "drop"}
        box.exec()
        return buttons.get(box.clickedButton(), "again")

    def begin_upload(self, path, title, folder="", privacy=""):
        self.shown_job = None
        self.open_work("Выкладываю на YouTube", "Шаг 2 из 2")
        self.uploader.add(path, title, folder, privacy or self.access.currentData())

    def cancel_upload(self):
        if self.uploader.temporary() and QMessageBox.question(
                self, "Отменить загрузку?", "Смонтированного видео на компьютере нет, "
                "после отмены его придётся монтировать заново. Отменить?") != QMessageBox.Yes:
            return
        self.uploader.cancel()
        self.close_work()

    def upload_now(self):
        """Монтирует во временную папку и выкладывает. Папка удаляется сама после загрузки."""
        if not self.info or self.proc:
            return
        out = self.target()
        if not out:
            return
        if not self.uploader.account.signed_in and not self.setup_youtube():
            self.status.setText("Чтобы выложить видео, сначала подключи YouTube")
            return
        self.title, ext = os.path.splitext(os.path.basename(out))
        try:
            folder = self.spare_folder()
        except OSError as e:
            self.status.setText(f"Не получилось создать временную папку: {e}")
            return
        self.export(os.path.join(folder, "video" + ext), folder)

    def spare_folder(self):
        """Временная папка на диске, где хватит места."""
        source = self.info.path
        places = [tempfile.gettempdir(), os.path.dirname(source)]

        def free(place):
            try:
                return shutil.disk_usage(place).free
            except OSError:
                return 0
        need = 3 * os.path.getsize(source) + 2 ** 30
        place = places[0] if free(places[0]) > need else max(places, key=free)
        sweep_spare(place)
        return tempfile.mkdtemp(prefix=SPARE, dir=place)

    def on_yt_signed(self, ok, reason):
        if not ok and QApplication.activeModalWidget() is None:
            self.yt_say(f"{reason}: кнопка «Настроить YouTube…»")
            self.close_work()
            self.show_yt_row()

    # --- обновление ---
    def update_app(self):
        """Первое нажатие скачивает новую версию, второе ставит её и перезапускает программу."""
        up = self.updater
        if not up.downloaded:
            self.update_btn.setEnabled(False)
            self.update_btn.setText("Проверяю…")
            up.start()
            return
        if self.proc or self.uploader.busy():
            self.status.setText("Подожди, пока видео сохранится и загрузится, потом нажми ещё раз")
            return
        if self.undo and QMessageBox.question(
                self, "Перезапустить?", "Видео откроется заново, но правки в нём пропадут. "
                "Перезапустить сейчас?") != QMessageBox.Yes:
            return
        try:
            up.install([self.info.path] if self.info else [])
        except OSError as e:
            self.status.setText(f"Обновление не встало: {e.strerror}. Работаем на старой версии")
            return
        self.close()

    def on_update_ready(self, version, news):
        self.update_btn.setText("Перезапустить")
        self.update_btn.setProperty("role", "main")
        self.update_btn.style().polish(self.update_btn)
        self.update_btn.setEnabled(True)
        self.status.setText(f"Скачал версию {version}{': ' + news if news else ''}. "
                            "Нажми «Перезапустить», когда будет удобно")

    def on_update_end(self, text):
        self.update_btn.setText("Обновить")
        self.update_btn.setProperty("role", "")
        self.update_btn.style().polish(self.update_btn)
        self.update_btn.setEnabled(True)
        self.status.setText(text)

    # --- сохранение ---
    def on_name(self, text):
        clean = clean_name(text)
        if clean != text:
            pos = self.name.cursorPosition() - (len(text) - len(clean))
            self.name.setText(clean)
            self.name.setCursorPosition(max(0, pos))
            self.status.setText('В названии нельзя: \\ / : * ? " < > |')

    def target(self):
        """Путь рядом с исходником по строке «Название» или None."""
        ext = self.ext.text()
        name = clean_name(self.name.text()).strip()
        if ext and name.lower().endswith(ext.lower()):
            name = name[:-len(ext)]
        name = name.rstrip(". ")
        if not name:
            self.status.setText("Впиши название")
            self.name.setFocus()
            return None
        return os.path.join(os.path.dirname(self.info.path), name + ext)

    def save(self):
        if not self.info or self.proc:
            return
        out = self.target()
        if not out:
            return
        if (os.path.exists(out) and not os.path.samefile(out, self.info.path)
                and QMessageBox.question(self, "Файл уже есть",
                                         f"{os.path.basename(out)} уже существует. Заменить?")
                != QMessageBox.Yes):
            return
        self.export(out)

    def save_as(self):
        if not self.info or self.proc:
            return
        out = self.target()
        if not out:
            return
        ext = self.ext.text()
        out, _ = QFileDialog.getSaveFileName(self, "Сохранить", out, f"Видео (*{ext})")
        if out:
            if not os.path.splitext(out)[1]:
                out += ext
            self.export(out)

    def commands(self):
        """[(команда ffmpeg, секунд работы)] для текущих правок."""
        p, tracks = self.project, self.chosen()
        pieces = p.pieces()
        if not pieces:
            raise ValueError("Так от видео ничего не останется")
        start, end, rate = pieces[0]
        if not p.exact():
            if len(pieces) == 1:
                return [(cutter.build_command(self.info, start, end, tracks, self.tmp), end - start)]
            self.folder = tempfile.mkdtemp(prefix=".videocut_", dir=os.path.dirname(self.tmp))
            return cutter.build_join_commands(self.info, pieces, tracks, self.tmp, self.folder)
        crop = self.crop_view.crop.getRect() if self.cropped() else None
        if len(pieces) == 1 and rate == 1:
            return [(cutter.build_exact_command(self.info, start, end, tracks, crop, self.tmp,
                                                self.gpu),
                     end - start)]
        return [(cutter.build_montage_command(self.info, pieces, tracks, crop, self.tmp, self.gpu),
                 p.length())]

    def export(self, out, direct=None):
        """direct — временная папка, в которой лежит out, если видео нужно только для YouTube."""
        if os.path.exists(out) and os.path.samefile(out, self.info.path):
            QMessageBox.warning(self, "Так нельзя", "Это исходный файл. Выбери другое имя.")
            return
        if self.uploader.holds(out):
            QMessageBox.warning(self, "Подожди", "Этот файл сейчас грузится на YouTube. "
                                "Дождись конца или выбери другое имя.")
            return
        root, ext = os.path.splitext(os.path.abspath(out))
        self.out, self.tmp, self.folder, self.direct = out, f"{root}.part{ext}", None, direct
        self.gpu, self.gpu_note = self.project.exact() and cutter.can_gpu(ext), ""
        try:
            self.todo = self.commands()
        except Exception as e:
            self.sweep()
            self.drop_direct()
            QMessageBox.critical(self, "Не сохранилось", str(e))
            return
        self.player.pause()
        self.cancelled = False
        lost = self.info.subs and len(self.project.pieces()) > 1
        self.status.setText(("Монтирую для YouTube" if direct else "Сохраняю")
                            + (" на видеокарте…" if self.gpu else "…") + (" Субтитры в видео из нескольких кусков не попадут." if lost else ""))
        self.begin_work()

    def begin_work(self):
        self.total = max(0.001, sum(seconds for _, seconds in self.todo))
        self.ready = 0.0
        two = bool(self.direct) or self.yt_check.isChecked()
        self.open_work("Монтирую видео" if two else "Сохраняю видео", "Шаг 1 из 2" if two else "",
                       can_hide=False)
        self.run_next()
        self.refresh()

    def run_next(self):
        cmd, self.doing = self.todo.pop(0)
        self.errors = ""
        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self.on_progress)
        self.proc.readyReadStandardError.connect(self.on_stderr)
        self.proc.finished.connect(self.on_finished)
        self.proc.errorOccurred.connect(self.on_proc_error)
        self.proc.started.connect(self.step_aside)
        self.proc.start(cmd[0], cmd[1:])

    def step_aside(self):
        """Просит Windows сначала обслуживать другие программы, а монтаж по остатку."""
        if sys.platform == "win32":
            kernel = ctypes.WinDLL("kernel32")
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x0200, False, self.proc.processId())  # право менять приоритет
            if handle:
                kernel.SetPriorityClass(ctypes.c_void_p(handle), 0x4000)  # ниже обычного
                kernel.CloseHandle(ctypes.c_void_p(handle))

    def on_progress(self):
        for line in bytes(self.proc.readAllStandardOutput()).decode(errors="replace").splitlines():
            key, _, value = line.partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                done = self.ready + min(self.doing, max(0, int(value) / 1e6))
                self.work.advance(done / self.total)

    def on_stderr(self):
        self.errors += bytes(self.proc.readAllStandardError()).decode(errors="replace")

    def on_proc_error(self, error):
        if error == QProcess.FailedToStart:  # finished в этом случае не придёт
            self.errors = "ffmpeg не запустился: " + self.proc.errorString()
            self.on_finished(1, QProcess.CrashExit)

    def sweep(self):
        """Убирает временные файлы."""
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = None

    def drop_direct(self):
        if self.direct:
            shutil.rmtree(self.direct, ignore_errors=True)
            self.direct = None

    def on_finished(self, code, exit_status):
        self.proc.deleteLater()
        self.proc = None
        ok = code == 0 and exit_status == QProcess.NormalExit and not self.cancelled
        if ok and self.todo:
            self.ready += self.doing
            self.run_next()
            return
        if not ok and not self.cancelled and self.gpu and "No space left" not in self.errors:
            self.gpu = False  # видеокарта не взялась, делаем то же самое процессором
            reason = cutter.gpu_trouble(self.errors)
            self.gpu_note = f"Видеокарта не взялась: {reason}" if reason else ""
            self.status.setText((f"{self.gpu_note}. " if reason else "") + "Монтирую процессором…")
            self.todo = self.commands()
            self.begin_work()
            return
        self.sweep()
        self.work_open = False
        try:
            if ok:
                os.replace(self.tmp, self.out)
            elif os.path.exists(self.tmp):
                os.remove(self.tmp)
        except OSError as e:
            ok, self.errors = False, str(e)
        if ok and self.direct:
            who = "по ссылке" if self.access.currentData() == "unlisted" else "только для тебя"
            self.status.setText(f"Смонтировал и выкладываю на YouTube, доступ {who}. "
                                "Программу пока не закрывай")
            folder, self.direct = self.direct, None
            self.begin_upload(self.out, self.title, folder)
        elif ok:
            self.status.setText(f"Готово: {self.out}")
            if self.yt_check.isChecked():
                self.begin_upload(self.out, os.path.splitext(os.path.basename(self.out))[0])
                if not self.uploader.account.signed_in:
                    self.on_yt_signed(False, "Видео ждёт входа в YouTube")
        elif self.cancelled:
            self.status.setText("Отменено")
        else:
            self.status.setText("Не сохранилось")
        if ok and self.gpu_note:
            self.status.setText(f"{self.status.text()}. {self.gpu_note}")
        self.drop_direct()
        self.show_crop()
        if not ok and not self.cancelled:
            QMessageBox.critical(self, "Не сохранилось", self.errors[-1500:] or f"ffmpeg: код {code}")

    def cancel(self):
        if self.proc:
            self.cancelled = True
            self.proc.kill()

    def closeEvent(self, e):
        if self.uploader.busy() and QMessageBox.question(
                self, "Видео ещё грузится", "Загрузка на YouTube не закончена. Прервать и выйти?"
                + (" Смонтированного видео на компьютере нет, оно пропадёт."
                   if self.uploader.temporary() else "")
        ) != QMessageBox.Yes:
            e.ignore()
            return
        self.uploader.cancel()
        if self.updater.downloaded:  # скачали, но не перезапустились: встанет к следующему запуску
            try:
                self.updater.install(launch=False)
            except OSError:
                pass
        self.updater.stop()
        if self.proc:
            self.cancelled = True
            proc = self.proc
            proc.kill()
            proc.waitForFinished(3000)
        self.timeline.thumbs.stop()
        self.player.stop()
        e.accept()


def main():
    app = QApplication(sys.argv)
    folder = tempfile.mkdtemp(prefix="videocut_")
    theme.apply(app, folder)
    QNetworkProxyFactory.setUseSystemConfiguration(True)
    app.setWindowIcon(QIcon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")))
    w = Window()
    w.show()
    w.updater.clean()
    if len(sys.argv) > 1:
        w.load(os.path.abspath(sys.argv[1]))
    else:
        QTimer.singleShot(0, lambda: w.open_replay(quiet=True))
    code = app.exec()
    shutil.rmtree(folder, ignore_errors=True)
    sys.exit(code)


if __name__ == "__main__":
    main()
