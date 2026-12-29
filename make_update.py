"""Готовит папку обновления: python make_update.py VideoCut.exe папка "что нового"."""
import hashlib
import json
import os
import sys

from update import VERSION

PART = 45 * 1024 * 1024  # GitHub ругается на файлы больше 50 МБ


def main(exe, folder, news):
    with open(exe, "rb") as f:
        body = f.read()
    os.makedirs(folder, exist_ok=True)
    parts = []
    for i in range(0, len(body), PART):
        parts.append(f"VideoCut-{VERSION}.{len(parts) + 1}")
        with open(os.path.join(folder, parts[-1]), "wb") as f:
            f.write(body[i:i + PART])
    with open(os.path.join(folder, "version.json"), "w", encoding="utf-8") as f:
        json.dump({"version": VERSION, "size": len(body), "sha256": hashlib.sha256(body).hexdigest(),
                   "parts": parts, "news": news}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(*sys.argv[1:])
