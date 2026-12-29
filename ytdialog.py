"""Окно подключения YouTube."""
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout)

import theme


class YouTubeDialog(QDialog):
    """Разовая настройка: ключ приложения из Google Cloud и вход в канал."""
    STEPS = """<p>Настраивается один раз, бесплатно. Нужен свой ключ Google, потому что
без него YouTube не пускает программы загружать видео.</p>
<ol>
<li>Открой <a href="https://console.cloud.google.com/auth/overview/personal">страницу личного
режима Google</a> под тем аккаунтом, где твой канал. Тип приложения выбери
<b>Desktop app</b>, согласись с условиями, нажми <b>Continue</b>.</li>
<li>В окошке с ключом нажми <b>Download JSON</b>. Сделай это сразу: потом ключ не покажут.
Никому этот файл не давай.</li>
<li>Открой <a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com">YouTube
Data API v3</a>, проверь, что сверху выбран новый проект (обычно personal-mode-app),
и нажми <b>Enable</b>.</li>
<li>Здесь выбери скачанный файл и войди в YouTube.</li>
</ol>
<p>Если страница Google на русском, кнопки могут называться чуть иначе.
Программа получает право только загружать видео. Ключ и вход хранятся на этом компьютере.</p>"""

    def __init__(self, uploader, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Подключение YouTube")
        self.uploader, self.account = uploader, uploader.account
        steps = QLabel(self.STEPS)
        steps.setWordWrap(True)
        steps.setOpenExternalLinks(True)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.key_btn = QPushButton("Выбрать JSON-файл…")
        self.key_btn.clicked.connect(self.pick)
        self.login_btn = QPushButton("Войти в YouTube")
        self.login_btn.setProperty("role", "main")
        self.login_btn.clicked.connect(self.login)
        self.logout_btn = QPushButton("Выйти")
        self.logout_btn.clicked.connect(self.logout)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        for w in (self.key_btn, self.login_btn, self.logout_btn):
            row.addWidget(w)
        row.addStretch()
        row.addWidget(close)
        box = QVBoxLayout(self)
        box.addWidget(steps)
        box.addWidget(self.state)
        box.addLayout(row)
        self.setFixedWidth(640)
        steps.setMinimumHeight(steps.heightForWidth(610))  # иначе Qt обрезает длинный текст
        self.state.setMinimumHeight(2 * self.state.fontMetrics().lineSpacing())
        self.steps = steps
        uploader.signed.connect(self.on_signed)
        self.finished.connect(lambda _: uploader.stop_sign_in())
        self.refresh()

    def showEvent(self, e):
        theme.dark_title(self)
        super().showEvent(e)

    def refresh(self, text=""):
        a = self.account
        self.state.setText(text or (
            "Подключено, видео будут загружаться сами." if a.signed_in else
            "Ключ есть, осталось войти." if a.has_client else "Пока не подключено."))
        busy = self.uploader.job is not None
        self.key_btn.setEnabled(not busy)
        self.login_btn.setEnabled(a.has_client and not a.signed_in)
        self.logout_btn.setEnabled(a.signed_in and not busy)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "JSON-файл из Google Cloud", "", "JSON (*.json)")
        if not path:
            return
        try:
            self.account.load_client(path)
        except (ValueError, OSError) as e:
            self.refresh(str(e))
            return
        self.uploader.token_until = 0
        self.refresh()

    def login(self):
        self.refresh("Открыл браузер, войди там и разреши загрузку. Окно не закрывай.")
        self.uploader.sign_in()

    def logout(self):
        self.uploader.token_until = 0
        self.account.set(refresh_token="")
        self.refresh()

    def on_signed(self, ok, reason):
        self.refresh("" if ok else reason)
        if ok:
            self.accept()
