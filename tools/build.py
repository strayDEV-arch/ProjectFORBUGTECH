"""Сборка переносной папки программы и архива для передачи заказчику.

Запуск: «Собрать программу.bat» или  .venv\\Scripts\\python.exe tools\\build.py
Удаляет и создаёт заново только свои результаты: build/, папку программы и архив текущей версии.
Архивы прежних версий в release/ остаются.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sverka import __version__  # noqa: E402

NAME = "SverkaEOM"
BUILD = ROOT / "build"
RELEASE = ROOT / "release"
APP = RELEASE / "Сверка ЭОМ"
DIST = RELEASE / f"Дистрибутивы {__version__}"
DOCUMENTS = (".xlsx", ".xlsm", ".xls", ".pdf", ".docx")

SHORTCUT = """@echo off
chcp 65001 >nul
set "APP_DIR=%~dp0"
powershell -NoProfile -Command "$d=$env:SHORTCUT_DIR; if(-not $d){$d=[Environment]::GetFolderPath('Desktop')}; $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Сверка сметы ЭОМ.lnk')); $s.TargetPath=Join-Path $env:APP_DIR 'SverkaEOM.exe'; $s.WorkingDirectory=$env:APP_DIR; $s.Save()"
if errorlevel 1 (echo Не получилось создать ярлык. Запускайте SverkaEOM.exe из этой папки.) else (echo Ярлык «Сверка сметы ЭОМ» создан на рабочем столе.)
if not defined SHORTCUT_DIR pause
"""


def make_icon(path: Path) -> None:
    """Лист с двумя колонками и галочкой: узнаваемо на рабочем столе даже мелко."""
    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8, 8, 248, 248), radius=48, fill=(12, 102, 67, 255))
    draw.rounded_rectangle((56, 40, 200, 216), radius=14, fill=(255, 255, 255, 255))
    for y in (74, 104, 134):
        draw.rectangle((76, y, 120, y + 12), fill=(12, 102, 67, 120))
        draw.rectangle((136, y, 180, y + 12), fill=(12, 102, 67, 120))
    draw.line((82, 178, 112, 200, 176, 154), fill=(200, 143, 0, 255), width=22, joint="curve")
    image.save(path, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])


def main() -> None:
    for folder in (BUILD, APP):
        if folder.exists():
            shutil.rmtree(folder)
    BUILD.mkdir()
    RELEASE.mkdir(exist_ok=True)
    icon = BUILD / "app.ico"
    make_icon(icon)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", NAME, "--icon", str(icon), "--add-data", f"{ROOT / 'ui'};ui",
        "--add-data", f"{ROOT / 'example'};example",
        "--add-data", f"{ROOT / 'sverka' / 'skills'};sverka/skills",
        "--exclude-module", "PySide6", "--exclude-module", "qtpy",
        "--exclude-module", "tkinter", "--exclude-module", "pytest", "--exclude-module", "numpy",
        "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD),
        str(ROOT / "run.py"),
    ], check=True, cwd=ROOT)

    shutil.copytree(BUILD / "dist" / NAME, APP)
    (APP / "Создать ярлык на рабочем столе.bat").write_bytes(SHORTCUT.replace("\n", "\r\n").encode("utf-8"))
    shutil.copyfile(ROOT / "tools" / "Прочти меня.txt", APP / "Прочти меня.txt")

    # в программу не должны попасть документы заказчика
    own = {p.name.lower() for p in ROOT.iterdir() if p.suffix.lower() in DOCUMENTS}
    leaked = [p for p in APP.rglob("*") if p.name.lower() in own]
    if leaked:
        raise SystemExit(f"В сборку попали документы заказчика: {leaked}")

    DIST.mkdir(exist_ok=True)
    archive = shutil.make_archive(str(DIST / f"{NAME}-{__version__}-windows"), "zip", RELEASE, APP.name)
    shutil.copyfile(ROOT / "tools" / "Установка.txt", DIST / "Установка.txt")
    acceptance_report = ROOT / "tools" / "Как проверена программа.pdf"
    if acceptance_report.is_file():
        shutil.copyfile(acceptance_report, DIST / acceptance_report.name)
    print(f"\nГотово.\nПапка программы: {APP}\nАрхив для передачи: {archive}")


if __name__ == "__main__":
    main()
