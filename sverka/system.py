"""Всё, что в Windows и Linux делается по-разному: запуск чужих программ, открытие файлов, уведомления."""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from .model import ReadError

WINDOWS = os.name == "nt"
NAME = "windows" if WINDOWS else "linux"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def clean_env(extra_path: str = "") -> dict:
    """Окружение для чужих программ.

    Собранная под Linux программа подключает собственные библиотеки через переменные окружения.
    Другим программам (Codex, редактору таблиц) они достаться не должны: те не запустятся.
    """
    env = dict(os.environ)
    if not WINDOWS and getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original is not None:
            env["LD_LIBRARY_PATH"] = original
        own = str(getattr(sys, "_MEIPASS", ""))
        for key in [k for k, v in env.items() if k.startswith(("QT_", "QTWEBENGINE")) and own and own in v]:
            del env[key]
    if extra_path:
        env["PATH"] = extra_path + os.pathsep + env.get("PATH", "")
    return env


def _version(folder: Path) -> list:
    return [int(n) for n in re.findall(r"\d+", folder.parent.name)]


def find_codex() -> str | None:
    found = shutil.which("codex")
    if found or WINDOWS:
        return found
    # программа, запущенная из меню, не видит настроек терминала: ищем там, куда Codex обычно ставят
    home = Path.home()
    places = [home / ".local/bin", home / ".npm-global/bin", home / ".bun/bin", Path("/usr/local/bin"),
              *sorted(home.glob(".nvm/versions/node/*/bin"), key=_version, reverse=True)]
    return next((str(p / "codex") for p in places if os.access(p / "codex", os.X_OK)), None)


def run_tool(command: list, data: bytes, timeout: float) -> subprocess.CompletedProcess:
    """Запускает программу и по истечении времени останавливает её вместе с дочерними процессами.

    Codex запускается через посредника: если остановить только его, ожидание ответа не закончится.
    """
    folder = "" if WINDOWS else os.path.dirname(command[0])    # рядом с codex обычно лежит и node
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=None if WINDOWS else clean_env(folder),
                               creationflags=_NO_WINDOW, start_new_session=not WINDOWS)
    try:
        out, err = process.communicate(data, timeout=timeout)
    except BaseException:
        _kill_tree(process)
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        raise
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def _kill_tree(process: subprocess.Popen) -> None:
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                           creationflags=_NO_WINDOW, timeout=15)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    process.kill()


def open_path(path: str) -> None:
    """Открывает файл программой, назначенной в системе."""
    problem = "Не получилось открыть файл: в системе не назначена программа для файлов такого вида."
    if WINDOWS:
        try:
            os.startfile(path)
        except OSError:
            raise ReadError(problem)
        return
    opener = shutil.which("xdg-open")
    if not opener:
        raise ReadError("Не получилось открыть файл: в системе нет команды xdg-open.")
    process = subprocess.Popen([opener, path], env=clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        if process.wait(timeout=3):
            raise ReadError(problem)
    except subprocess.TimeoutExpired:
        pass                                    # программа открылась и продолжает работать


def open_url(url: str) -> None:
    """Открывает безопасную HTTPS-ссылку в системном браузере."""
    import webbrowser

    if not url.startswith("https://"):
        raise ReadError("Разрешены только защищённые ссылки https://.")
    if WINDOWS:
        if not webbrowser.open(url):
            raise ReadError("Не удалось открыть браузер.")
        return
    opener = shutil.which("xdg-open")
    if opener:
        subprocess.Popen(
            [opener, url],
            env=clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return
    if not webbrowser.open(url):
        raise ReadError("Не удалось открыть браузер.")


def notify(title: str, text: str) -> None:
    """Уведомление в Linux; если в системе его показать нечем, молча пропускаем."""
    tool = shutil.which("notify-send")
    if tool:
        try:
            subprocess.Popen([tool, "--app-name", title, title, text], env=clean_env(),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def same_file(first: str, second: str) -> bool:
    """Один и тот же файл, даже если путь записан иначе (в Windows регистр букв не важен)."""
    try:
        if os.path.samefile(first, second):
            return True
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))
