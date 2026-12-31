"""Загрузка на YouTube: вход через браузер и отправка файла по частям (только приватно)."""
import base64
import hashlib
import json
import os
import secrets
import shutil
import time
from collections import deque

from PySide6.QtCore import QObject, QStandardPaths, QTimer, QUrl, QUrlQuery, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import (QHostAddress, QNetworkAccessManager, QNetworkRequest,
                               QTcpServer)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPE = "https://www.googleapis.com/auth/youtube.upload"  # только загрузка, без доступа к каналу
CHUNK = 16 * 1024 * 1024  # должно делиться на 256 КБ
RETRIES = 8


class Account:
    """Ключ приложения и вход пользователя, лежат в профиле Windows."""

    def __init__(self, path=None):
        folder = QStandardPaths.writableLocation(QStandardPaths.GenericConfigLocation)
        self.path = path or os.path.join(folder, "VideoCut", "youtube.json")
        self.data = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.data = data
        except (OSError, ValueError):
            pass

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
                  "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)

    def set(self, **values):
        self.data.update(values)
        self.save()

    @property
    def has_client(self):
        return bool(self.data.get("client_id") and self.data.get("client_secret"))

    @property
    def signed_in(self):
        return self.has_client and bool(self.data.get("refresh_token"))

    def load_client(self, path):
        """Читает JSON, скачанный из Google Cloud."""
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError):
            raise ValueError("Это не похоже на JSON-файл из Google Cloud")
        if isinstance(data, dict) and "web" in data:
            raise ValueError("Это клиент типа «Web application», а нужен «Desktop app»")
        try:
            client = data["installed"]
            values = {"client_id": client["client_id"], "client_secret": client["client_secret"]}
        except (KeyError, TypeError):
            raise ValueError("В файле нет ключа. Нужен JSON клиента типа «Desktop app»")
        self.set(**values, refresh_token="")


def _error_text(status, body, fallback):
    """Понятный текст из ответа Google."""
    try:
        err = json.loads(body)["error"]
        if isinstance(err, str):  # ответ сервера входа
            code, message = err, json.loads(body).get("error_description", "")
        else:
            code = (err.get("errors") or [{}])[0].get("reason", "")
            message = err.get("message", "")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return f"{fallback} (код {status})" if status else fallback
    known = {
        "quotaExceeded": "Дневной лимит загрузок через API исчерпан, попробуй завтра",
        "uploadLimitExceeded": "YouTube больше не принимает видео на этот канал сегодня",
        "youtubeSignupRequired": "У этого аккаунта Google нет канала на YouTube, сначала создай его",
        "accessNotConfigured": "В проекте Google Cloud не включён YouTube Data API v3",
        "invalid_client": "Google не узнал ключ приложения, выбери JSON-файл заново",
        "invalidTitle": "YouTube не принял такое название",
    }
    return known.get(code) or f"{message or code} ({code or status})"


def _header(reply, name):
    for key, value in reply.rawHeaderPairs():
        if bytes(key).decode("latin-1").lower() == name:
            return bytes(value).decode("latin-1")
    return ""


class Uploader(QObject):
    """Очередь загрузок. Доступ бывает private («только я») и unlisted («по ссылке»)."""
    progress = Signal(str, int)  # название, проценты
    part = Signal(float)  # то же точнее, от 0 до 1
    message = Signal(str)
    done = Signal(str, str, str, str, str)  # название, ссылка, канал, доступ, какой просили
    failed = Signal(str, str, str, str, str)  # название, причина, файл, его временная папка, доступ
    signed = Signal(bool, str)
    changed = Signal()

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account = account
        self.net = QNetworkAccessManager(self)
        self.queue = deque()
        self.job = None
        self.reply = None
        self.server = None
        self.token, self.token_until = "", 0
        self.retry_ms = 1000
        self.timer = QTimer(self, singleShot=True)

    # --- сеть ---
    def _send(self, verb, url, body=b"", headers=None, done=None, on_progress=None):
        req = QNetworkRequest(QUrl(url))
        # 308 у загрузок значит «жду продолжения», а не переадресацию
        req.setAttribute(QNetworkRequest.RedirectPolicyAttribute,
                         QNetworkRequest.ManualRedirectPolicy)
        req.setTransferTimeout(60000)
        for name, value in (headers or {}).items():
            req.setRawHeader(name.encode(), value.encode())
        reply = self.net.sendCustomRequest(req, verb.encode(), body)
        self.reply = reply
        if on_progress:
            reply.uploadProgress.connect(on_progress)

        def finished():
            reply.deleteLater()
            if self.reply is not reply:
                return  # отменили
            self.reply = None
            status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) or 0
            done(status, bytes(reply.readAll()), reply)
        reply.finished.connect(finished)

    def _drop_reply(self):
        reply, self.reply = self.reply, None
        if reply:
            reply.abort()

    # --- вход ---
    def sign_in(self):
        """Открывает браузер и ждёт, пока Google вернёт код на локальный адрес."""
        self.stop_sign_in()
        self.server = QTcpServer(self)
        if not self.server.listen(QHostAddress(QHostAddress.LocalHost), 0):
            self.server = None
            self.signed.emit(False, "Не удалось открыть локальный порт для входа")
            return
        self.server.newConnection.connect(self._on_browser)
        self.redirect = f"http://127.0.0.1:{self.server.serverPort()}"
        self.state = secrets.token_urlsafe(24)
        self.verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        url, query = QUrl(AUTH_URL), QUrlQuery()
        for k, v in {"client_id": self.account.data["client_id"], "redirect_uri": self.redirect,
                     "response_type": "code", "scope": SCOPE, "state": self.state,
                     "code_challenge": challenge, "code_challenge_method": "S256",
                     "access_type": "offline", "prompt": "consent"}.items():
            query.addQueryItem(k, bytes(QUrl.toPercentEncoding(v)).decode())
        url.setQuery(query)
        QDesktopServices.openUrl(url)

    def stop_sign_in(self):
        if self.server:
            self.server.close()
            self.server.deleteLater()
            self.server = None

    def _on_browser(self):
        while self.server and self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.disconnected.connect(sock.deleteLater)
            sock.readyRead.connect(lambda s=sock: self._on_request(s))
            if sock.bytesAvailable():
                self._on_request(sock)

    def _on_request(self, sock):
        if not sock.canReadLine() or not self.server:
            return
        parts = bytes(sock.readLine()).decode("ascii", "replace").split()
        query = QUrlQuery(QUrl(parts[1]).query()) if len(parts) > 1 else QUrlQuery()

        def get(name):
            return query.queryItemValue(name, QUrl.FullyDecoded)
        mine = secrets.compare_digest(get("state").encode(), self.state.encode())
        code, error = get("code"), get("error")
        ok = mine and bool(code)
        text = ("Готово, можно вернуться в VideoCut" if ok else
                "Вход отменён, вернись в VideoCut" if mine else "Нет")
        page = f"<!doctype html><meta charset=utf-8><title>VideoCut</title><h2>{text}</h2>".encode()
        sock.write(b"HTTP/1.1 " + (b"200 OK" if mine else b"404 Not Found") +
                   b"\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n"
                   b"Content-Length: " + str(len(page)).encode() + b"\r\n\r\n" + page)
        sock.disconnectFromHost()
        if not mine:
            return  # чужой запрос (например, favicon), ждём дальше
        QTimer.singleShot(0, self.stop_sign_in)
        if not ok:
            self.signed.emit(False, "Вход отменён" if error == "access_denied" else f"Google: {error}")
            return
        self._token_request({"grant_type": "authorization_code", "code": code,
                             "code_verifier": self.verifier, "redirect_uri": self.redirect},
                            self._on_first_token)

    def _token_request(self, fields, done):
        query = QUrlQuery()
        fields = {**fields, "client_id": self.account.data["client_id"],
                  "client_secret": self.account.data["client_secret"]}
        for k, v in fields.items():
            query.addQueryItem(k, bytes(QUrl.toPercentEncoding(v)).decode())
        self._send("POST", TOKEN_URL, query.toString(QUrl.FullyEncoded).encode(),
                   {"Content-Type": "application/x-www-form-urlencoded"}, done)

    def _keep_token(self, body):
        data = json.loads(body)
        self.token = data["access_token"]
        self.token_until = time.time() + int(data.get("expires_in", 3600)) - 120
        return data

    def _on_first_token(self, status, body, reply):
        try:
            if status != 200:
                raise ValueError(_error_text(status, body, "Нет связи с Google"))
            data = self._keep_token(body)
            if SCOPE not in data.get("scope", SCOPE).split():
                raise ValueError("Не поставлена галка на разрешение загружать видео, войди ещё раз")
            if not data.get("refresh_token"):
                raise ValueError("Google не выдал постоянный вход, попробуй ещё раз")
            self.account.set(refresh_token=data["refresh_token"])
        except (ValueError, KeyError, OSError) as e:
            self.signed.emit(False, str(e))
            return
        self.signed.emit(True, "")
        self._next()

    # --- очередь ---
    def add(self, path, title, folder="", privacy="private"):
        """folder — временная папка с файлом: удалится, когда видео загрузится или его отменят."""
        title = title.replace("<", "").replace(">", "").strip()[:100] or "Видео"
        self.queue.append({"path": path, "title": title, "folder": folder,
                           "privacy": "unlisted" if privacy == "unlisted" else "private"})
        self.changed.emit()
        self._next()

    def busy(self):
        return self.job is not None or bool(self.queue)

    def jobs(self):
        return list(self.queue) + ([self.job] if self.job else [])

    def temporary(self):
        """Есть ли в очереди видео, которых больше нигде на компьютере нет."""
        return any(j["folder"] for j in self.jobs())

    def holds(self, path):
        return any(os.path.normcase(os.path.abspath(j["path"])) ==
                   os.path.normcase(os.path.abspath(path)) for j in self.jobs())

    def cancel(self):
        jobs = self.jobs()
        self.queue.clear()
        self._finish()
        for job in jobs:
            self._clean(job)

    @staticmethod
    def _clean(job):
        if job["folder"]:
            shutil.rmtree(job["folder"], ignore_errors=True)

    def _finish(self):
        self.timer.stop()
        self._drop_reply()
        job, self.job = self.job, None
        if job and job.get("file"):
            job["file"].close()
        self.changed.emit()

    def _fail(self, reason):
        job = self.job
        self._finish()
        self.failed.emit(job["title"], reason, job["path"], job["folder"], job["privacy"])
        self._next()

    def _next(self):
        if self.job or not self.queue or not self.account.signed_in or self.reply:
            return
        self.job = self.queue.popleft()
        self.job.update(offset=0, url="", tries=0)
        try:
            self.job["size"] = os.path.getsize(self.job["path"])
            self.job["file"] = open(self.job["path"], "rb")
        except OSError as e:
            self._fail(f"Не открылся файл: {e}")
            return
        self.changed.emit()
        self.progress.emit(self.job["title"], 0)
        self._step()

    def _step(self):
        """Следующее действие: обновить вход, начать загрузку или отправить кусок."""
        job = self.job
        if not job:
            return
        if time.time() >= self.token_until:
            self._token_request({"grant_type": "refresh_token",
                                 "refresh_token": self.account.data["refresh_token"]},
                                self._on_token)
        elif not job["url"]:
            meta = {"snippet": {"title": job["title"], "categoryId": "22"},
                    "status": {"privacyStatus": job["privacy"]}}
            self._send("POST", UPLOAD_URL + "?uploadType=resumable&part=snippet,status",
                       json.dumps(meta).encode(),
                       {"Authorization": f"Bearer {self.token}",
                        "Content-Type": "application/json; charset=UTF-8",
                        "X-Upload-Content-Length": str(job["size"]),
                        "X-Upload-Content-Type": "application/octet-stream"}, self._on_session)
        elif job.get("ask"):  # после обрыва узнаём, сколько уже дошло
            self._send("PUT", job["url"], b"", {"Authorization": f"Bearer {self.token}",
                                                "Content-Range": f"bytes */{job['size']}"},
                       self._on_chunk)
        else:
            try:
                job["file"].seek(job["offset"])
                data = job["file"].read(CHUNK)
            except OSError as e:
                self._fail(f"Файл не читается: {e}")
                return
            if not data:
                self._fail("Файл изменился во время загрузки")
                return
            end = job["offset"] + len(data) - 1
            self._send("PUT", job["url"], data,
                       {"Authorization": f"Bearer {self.token}",
                        "Content-Type": "application/octet-stream",
                        "Content-Range": f"bytes {job['offset']}-{end}/{job['size']}"},
                       self._on_chunk, self._on_sent)

    def _on_sent(self, sent, total):
        if self.job and total > 0:  # в конце Qt присылает ещё и пустой сигнал 0/0
            part = (self.job["offset"] + sent) / max(1, self.job["size"])
            self.progress.emit(self.job["title"], min(99, int(part * 100)))
            self.part.emit(min(0.999, part))

    def _retry(self, reason):
        job = self.job
        job["tries"] += 1
        if job["tries"] > RETRIES:
            self._fail(reason)
            return
        job["ask"] = bool(job["url"])
        self.message.emit("Связь с YouTube прервалась, пробую ещё раз…")
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._step)
        self.timer.start(min(64, 2 ** (job["tries"] - 1)) * self.retry_ms)

    def _on_token(self, status, body, reply):
        if status == 200:
            try:
                self._keep_token(body)
            except (ValueError, KeyError):
                self._retry("Google прислал непонятный ответ")
                return
            self._step()
        elif status == 0 or status == 429 or status >= 500:
            self._retry("Нет связи с Google")
        elif b"invalid_grant" in body:  # вход протух: вернём видео в очередь и попросим войти
            job = self.job
            self._finish()
            self.account.set(refresh_token="")
            self.queue.appendleft({k: job[k] for k in ("path", "title", "folder", "privacy")})
            self.changed.emit()
            self.signed.emit(False, "Вход в YouTube устарел, войди ещё раз")
        else:
            self._fail(_error_text(status, body, "Google не пустил"))

    def _on_session(self, status, body, reply):
        url = _header(reply, "location")
        if status == 200 and url:
            self.job["url"] = url
            self._step()
        else:
            self._bad(status, body)

    def _on_chunk(self, status, body, reply):
        job = self.job
        if status in (200, 201):
            try:
                data = json.loads(body)
                video = data["id"]
            except (ValueError, KeyError, TypeError):
                self._fail("Загрузилось, но YouTube прислал непонятный ответ, проверь в Студии")
                return
            self._finish()
            self._clean(job)
            self.done.emit(job["title"], f"https://youtu.be/{video}",
                           data.get("snippet", {}).get("channelTitle", ""),
                           data.get("status", {}).get("privacyStatus", ""), job["privacy"])
            self._next()
        elif status == 308:
            got = _header(reply, "range")  # bytes=0-12345
            offset = int(got.rsplit("-", 1)[1]) + 1 if "-" in got else 0
            if offset > job["offset"]:
                job["tries"] = 0
            elif not job.get("ask"):
                self._retry("YouTube не принимает данные")
                return
            job["offset"], job["ask"] = offset, False
            self._step()
        elif status in (404, 410):  # сеанс загрузки умер, начинаем сначала
            job["url"], job["offset"] = "", 0
            self._retry("YouTube потерял загрузку")
        else:
            self._bad(status, body)

    def _bad(self, status, body):
        if status == 401 and self.job["tries"] < 2:
            self.token_until = 0
            self._retry("Google не пустил")
        elif status == 0 or status in (408, 429) or status >= 500:
            self._retry(_error_text(status, body, "Нет связи с YouTube"))
        else:
            self._fail(_error_text(status, body, "YouTube не принял видео"))
