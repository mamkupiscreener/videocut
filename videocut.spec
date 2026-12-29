# pyinstaller videocut.spec
a = Analysis(["videocut.py"], datas=[("icon.ico", ".")],
             excludes=["tkinter", "numpy", "PIL", "unittest", "PySide6.QtQml", "PySide6.QtQuick"])
DROP = ("opengl32sw.dll", "qt6quick", "qt6qml", "qt6pdf", "qt6virtualkeyboard", "qt6svg", "translations")
a.binaries = [b for b in a.binaries if not any(d in b[0].lower() for d in DROP)]
a.datas = [d for d in a.datas if "translations" not in d[0].lower()]
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, name="VideoCut",
          console=False, icon="icon.ico", upx=False)
