# VideoCut

Простой видеоредактор для Windows: открыл, отрезал лишнее, сохранил или сразу выложил на YouTube.

- Обрезка без потери качества, удаление кусков из середины, ускорение кусков в 2–5 раз
- Обрезка картинки, в том числе под вертикальный формат
- Выключение любой звуковой дорожки
- Загрузка на свой YouTube-канал с доступом «только для меня», файл на компьютере не остаётся
- При запуске открывает последний мгновенный повтор NVIDIA
- Во время сохранения и загрузки показывает проценты и сколько осталось

Новые версии программа скачивает сама по кнопке «Обновить» из ветки `files`.

## Сборка

Нужен Python 3.12 на Windows.

```
pip install -r requirements.txt pyinstaller
pyinstaller videocut.spec
```

Обновление: поднять `VERSION` в `update.py`, собрать, затем

```
python make_update.py dist/VideoCut.exe папка "что нового"
```

и положить содержимое папки в ветку `files`.

## Чужой код внутри

- [FFmpeg](https://ffmpeg.org) (GPL) из пакета [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg)
- [Qt и PySide6](https://doc.qt.io/qtforpython-6/) (LGPL)
- [PyAV](https://github.com/PyAV-Org/PyAV) (BSD)
