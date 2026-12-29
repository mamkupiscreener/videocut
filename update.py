"""Обновление программы: новая версия скачивается с GitHub и встаёт на место старой."""
import hashlib
import json
import os
import re
import subprocess
import sys

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

VERSION = 5
# version.json и куски программы: у GitHub один файл не может быть больше 100 МБ
SOURCE = "https://raw.githubusercontent.com/mamkupiscreener/videocut/files/"


class Updater(QObject):
    progress = Signal(int)  # проценты
    ready = Signal(int, str)  # номер скачанной версии, что нового
    latest = Signal()  # новее ничего нет
    failed = Signal(str)

    def __init__(self, parent=None, exe=None, source=SOURCE, version=VERSION):
        super().__init__(parent)
        self.exe = exe or (sys.executable if getattr(sys, "frozen", False) else "")
        self.source, self.version = source, version
        self.new, self.old = self.exe + ".new", self.exe + ".old"
        self.net = QNetworkAccessManager(self)
        self.reply = self.file = self.info = None
        self.downloaded = False

    def busy(self):
        return self.reply is not None

    def _get(self, name, done, on_data=None):
        req = QNetworkRequest(QUrl(self.source + name))
        req.setTransferTimeout(30000)
        req.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.AlwaysNetwork)
        reply = self.reply = self.net.get(req)
        if on_data:
            reply.readyRead.connect(lambda: self.reply is reply and on_data(reply))

        def finished():
            reply.deleteLater()
            if self.reply is reply:  # иначе уже отменили
                self.reply = None
                done(reply)
        reply.finished.connect(finished)

    # --- проверка и скачивание ---
    def start(self):
        if not self.busy():
            self.downloaded = False
            self._get("version.json", self._on_info)

    def _on_info(self, reply):
        if reply.error() == QNetworkReply.ContentNotFoundError:
            self.latest.emit()  # обновлений ещё ни разу не выкладывали
            return
        if reply.error() != QNetworkReply.NoError:
            self.failed.emit("Не получилось проверить обновления, нет связи с GitHub")
            return
        try:
            info = json.loads(bytes(reply.readAll()))
            self.info = {"version": int(info["version"]), "size": int(info["size"]),
                         "sha256": str(info["sha256"]).lower(), "news": str(info.get("news", "")),
                         "parts": [str(p) for p in info["parts"]]}
            if not all(re.fullmatch(r"[\w.-]+", p) for p in self.info["parts"]):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self.failed.emit("На GitHub лежит непонятное описание обновления")
            return
        if self.info["version"] <= self.version:
            self.latest.emit()
            return
        try:
            self.file = open(self.new, "wb")
        except OSError:
            self.failed.emit("Не могу записать обновление в папку программы. "
                             "Перенеси её, например, на рабочий стол")
            return
        self.hash, self.got, self.todo = hashlib.sha256(), 0, list(self.info["parts"])
        self.progress.emit(0)
        self._next_part()

    def _next_part(self):
        self._get(self.todo.pop(0), self._on_part, self._on_data)

    def _on_data(self, reply):
        data = bytes(reply.readAll())
        try:
            self.file.write(data)
        except OSError as e:
            self.stop()
            self.failed.emit(f"Обновление не записалось: {e.strerror}")
            return
        self.hash.update(data)
        self.got += len(data)
        self.progress.emit(min(99, int(self.got / max(1, self.info["size"]) * 100)))

    def _on_part(self, reply):
        if reply.error() != QNetworkReply.NoError:
            self.stop()
            self.failed.emit("Обновление не докачалось, попробуй ещё раз")
            return
        self._on_data(reply)
        if not self.file:
            return
        if self.todo:
            self._next_part()
            return
        self.file.close()
        self.file = None
        if self.got != self.info["size"] or self.hash.hexdigest() != self.info["sha256"]:
            self.stop()
            self.failed.emit("Обновление скачалось с ошибкой, попробуй ещё раз")
            return
        self.downloaded = True
        self.ready.emit(self.info["version"], self.info["news"])

    def stop(self):
        """Прерывает скачивание и убирает недокачанное."""
        reply, self.reply = self.reply, None
        if reply:
            reply.abort()
        if self.file:
            self.file.close()
            self.file = None
        self.downloaded = False
        self._remove(self.new)

    # --- установка ---
    def install(self, args=(), launch=True):
        """Меняет файл программы и запускает новую версию. Старую после этого надо закрыть."""
        self._remove(self.old)
        os.rename(self.exe, self.old)  # запущенный exe Windows не даёт удалить, но даёт переименовать
        try:
            os.rename(self.new, self.exe)
            if launch:
                # без этой переменной новая версия возьмёт распакованные файлы старой
                env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
                subprocess.Popen([self.exe, *args], env=env, cwd=os.path.dirname(self.exe))
        except OSError:
            if os.path.exists(self.exe):
                os.replace(self.exe, self.new)
            os.rename(self.old, self.exe)
            raise
        self.downloaded = False

    @staticmethod
    def _remove(path):
        try:
            os.remove(path)
        except OSError:
            return not os.path.exists(path)
        return True

    def clean(self, tries=30):
        """Убирает прошлую версию. Сразу после обновления она ещё секунду-другую закрывается."""
        if self.exe and not self._remove(self.old) and tries:
            QTimer.singleShot(1000, lambda: self.clean(tries - 1))
