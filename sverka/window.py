"""Запуск настольного окна."""
from __future__ import annotations

import ctypes
import os
import sys
import traceback
from pathlib import Path

from sverka import system
from sverka.api import TITLE, Api

# подписи окон выбора файла; без этого в Linux они на английском
LINUX_TEXTS = {"linux.openFile": "Открыть файл", "linux.openFiles": "Открыть файлы",
               "linux.openFolder": "Открыть папку", "global.saveFile": "Сохранить файл"}


def ui_path() -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return str(base / "ui" / "index.html")


def main() -> None:
    api = Api()
    try:
        _window(api)
    except Exception:
        # у программы без консоли ошибка запуска иначе пройдёт молча
        api._log(traceback.format_exc())
        if not system.WINDOWS:
            message = f"Не получилось открыть окно программы. Подробности: {api._storage.root / 'log.txt'}"
            print(message, file=sys.stderr)
            system.notify(TITLE, message)
            raise
        text = ["Не получилось открыть окно программы.",
                "Если программа распакована из архива из интернета, разблокируйте архив в его свойствах "
                "и распакуйте заново.",
                f"Подробности: {api._storage.root / 'log.txt'}"]
        ctypes.windll.user32.MessageBoxW(None, "\n\n".join(text), TITLE, 0x10)
        sys.exit(1)


def _window(api: Api) -> None:
    if not system.WINDOWS:
        os.environ.setdefault("QT_API", "pyside6")
    import webview
    from webview.dom import DOMEventHandler

    window = webview.create_window(TITLE, ui_path(), js_api=api, width=1440, height=900,
                                   min_size=(1100, 650), maximized=True, text_select=True)
    api._window = window

    def enable_drop():
        # перетаскивание файлов в окно: настоящий путь к файлу доступен только на стороне Python.
        # dragover обрабатывается в JS (без IPC-нагрузки 60 раз/сек), Python слушает только финальный drop.
        window.events.loaded.wait()
        window.dom.document.events.drop += DOMEventHandler(api._on_drop, True, False)

    if system.WINDOWS:
        webview.start(enable_drop)
    else:
        keep = _russian_qt()                  # переводчик должен жить, пока открыто окно
        webview.start(enable_drop, gui="qt", localization=LINUX_TEXTS)
        del keep


def _russian_qt():
    """Русские кнопки в стандартных окнах Qt и связь окна с ярлыком в меню."""
    from PySide6.QtCore import QLibraryInfo, QTranslator
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)
    QGuiApplication.setDesktopFileName("sverka-eom")
    icon = Path(ui_path()).parent / "icon.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    translator = QTranslator(app)
    if translator.load("qtbase_ru", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    return app, translator
