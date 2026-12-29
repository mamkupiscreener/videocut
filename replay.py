"""Поиск последнего мгновенного повтора NVIDIA (ShadowPlay)."""
import os

from PySide6.QtCore import QStandardPaths

KEY = r"Software\NVIDIA Corporation\Global\ShadowPlay\NVSPCAPS"


def is_replay(path):
    """Повторы называются «Игра 2026.12.29 - 11.48.25.03.DVR.mp4», обычные записи — без DVR."""
    return path.lower().endswith(".dvr.mp4")


def nvidia_folder():
    """Папка записей из настроек NVIDIA или пустая строка."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            raw = winreg.QueryValueEx(key, "DefaultPathW")[0] or ""
    except (ImportError, OSError):
        return ""
    if isinstance(raw, bytes):  # путь лежит там двоичным куском в UTF-16
        raw = raw.decode("utf-16-le", "ignore")
    return str(raw).split("\0")[0].strip()


def _files(folder, deeper=True):
    """(время, путь) повторов в папке и в папках игр внутри неё."""
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                try:
                    if is_replay(e.name) and e.is_file():
                        yield e.stat().st_mtime, e.path
                    elif deeper and e.is_dir():
                        yield from _files(e.path, False)
                except OSError:
                    pass
    except OSError:
        pass


def latest(known=""):
    """Путь к самому свежему повтору или пустая строка. known — папка, где они уже встречались."""
    folders = {os.path.normcase(os.path.abspath(f)): f for f in (
        nvidia_folder(), known, QStandardPaths.writableLocation(QStandardPaths.MoviesLocation)) if f}
    return max((found for f in folders.values() for found in _files(f)), default=(0, ""))[1]
