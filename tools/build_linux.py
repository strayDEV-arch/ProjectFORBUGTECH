"""Сборка программы для Linux и пакета .deb. Выполняется внутри окружения Debian 12 (см. tools/linux).

Аргумент: папка, куда положить результаты. Собранное на Debian 12 работает и на более новых
системах, в том числе на Arch Linux.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from build import DOCUMENTS, make_icon  # noqa: E402
from sverka import __version__  # noqa: E402

NAME = "sverka-eom"
TITLE = "Сверка сметы ЭОМ"
BUILD = ROOT / "build-linux"
FONTS = Path("/usr/share/fonts/truetype/crosextra")
# Эти библиотеки берутся из системы. Вложенные копии из Debian мешали графическому драйверу
# более новой системы (Arch): окно программы не открывалось.
SYSTEM_LIBRARIES = (
    "libstdc++.so.6", "libgcc_s.so.1", "libgbm.so.1", "libdrm.so.2", "libX11.so.6", "libX11-xcb.so.1",
    "libxcb.so.1", "libexpat.so.1", "libfontconfig.so.1", "libfreetype.so.6", "libharfbuzz.so.0",
    "libz.so.1", "libzstd.so.1", "liblzma.so.5", "libffi.so.8", "libasound.so.2",
)

DESKTOP = f"""[Desktop Entry]
Type=Application
Name={TITLE}
Comment=Сверка эталонной сметы с проектной спецификацией
Exec={NAME}
Icon={NAME}
Terminal=false
Categories=Office;
StartupWMClass={NAME}
"""

CONTROL = """Package: sverka-eom
Version: {version}
Section: misc
Priority: optional
Architecture: amd64
Installed-Size: {size}
Depends: libc6 (>= 2.36), libstdc++6, libgcc-s1, libgl1, libegl1, libgbm1, libdrm2, libx11-6, libx11-xcb1,
 libxcb1, libexpat1, libfontconfig1, libfreetype6, libharfbuzz0b, zlib1g, libzstd1, liblzma5, libffi8,
 libasound2 | libasound2t64, xkb-data, fonts-dejavu-core, libdbus-1-3, libglib2.0-0 | libglib2.0-0t64, xdg-utils
Recommends: libnotify-bin
Maintainer: Sverka EOM <noreply@localhost>
Description: Сверка эталонной сметы с проектной спецификацией (раздел ЭОМ)
 Находит расхождения в количестве и характеристиках оборудования и материалов
 и составляет отчёт в Excel.
"""


def bundle() -> Path:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    ui = BUILD / "ui"
    shutil.copytree(ROOT / "ui", ui)
    make_icon(BUILD / "app.ico")
    Image.open(BUILD / "app.ico").save(ui / "icon.png")
    (ui / "fonts").mkdir()
    for style in ("Regular", "Bold", "Italic", "BoldItalic"):
        shutil.copyfile(FONTS / f"Carlito-{style}.ttf", ui / "fonts" / f"Carlito-{style}.ttf")
    shutil.copyfile("/usr/share/doc/fonts-crosextra-carlito/copyright", ui / "fonts" / "LICENSE-Carlito.txt")
    hidden = ["webview.platforms.qt", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore",
              "PySide6.QtWebChannel", "PySide6.QtNetwork", "PySide6.QtPrintSupport"]
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
               "--name", NAME, "--add-data", f"{ui}:ui", "--add-data", f"{ROOT / 'example'}:example",
               "--add-data", f"{ROOT / 'sverka' / 'skills'}:sverka/skills",
               "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD)]
    for module in hidden:
        command += ["--hidden-import", module]
    for module in ("tkinter", "pytest", "numpy", "gi", "PyQt5", "PyQt6"):
        command += ["--exclude-module", module]
    subprocess.run(command + [str(ROOT / "run.py")], check=True, cwd=ROOT)
    app = BUILD / "dist" / NAME
    for path in list(app.rglob("*.so*")):
        if path.name in SYSTEM_LIBRARIES:
            path.unlink()
    return app


def check_no_documents(folder: Path) -> None:
    leaked = [p for p in folder.rglob("*") if p.suffix.lower() in DOCUMENTS and "example" not in p.relative_to(folder).parts[:2]]
    if leaked:
        raise SystemExit(f"В сборку попали документы: {leaked}")


def tree(app: Path, root: Path) -> None:
    """Раскладывает программу так, как она будет лежать в системе."""
    shutil.copytree(app, root / "opt" / NAME, symlinks=True)
    (root / "usr/bin").mkdir(parents=True)
    (root / "usr/bin" / NAME).symlink_to(f"/opt/{NAME}/{NAME}")
    (root / "usr/share/applications").mkdir(parents=True)
    (root / "usr/share/applications" / f"{NAME}.desktop").write_text(DESKTOP, encoding="utf-8")
    icons = root / "usr/share/icons/hicolor/256x256/apps"
    icons.mkdir(parents=True)
    Image.open(BUILD / "app.ico").save(icons / f"{NAME}.png")
    docs = root / "usr/share/doc" / NAME
    docs.mkdir(parents=True)
    shutil.copyfile(ROOT / "tools" / "Прочти меня Linux.txt", docs / "Прочти меня.txt")
    for path in root.rglob("*"):
        if not path.is_symlink():
            executable = path.is_dir() or path.stat().st_mode & 0o111
            path.chmod(0o755 if executable else 0o644)
    root.chmod(0o755)


def deb(app: Path, out: Path) -> Path:
    root = BUILD / "deb"
    tree(app, root)
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink()) // 1024
    (root / "DEBIAN").mkdir()
    (root / "DEBIAN").chmod(0o755)
    (root / "DEBIAN/control").write_text(CONTROL.format(version=__version__, size=size), encoding="utf-8")
    target = out / f"{NAME}_{__version__}_amd64.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(root), str(target)], check=True)
    return target


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    app = bundle()
    check_no_documents(app)
    print("deb:", deb(app, out))
    # дерево файлов для пакета Arch собирается из того же результата
    root = BUILD / "tree"
    tree(app, root)
    subprocess.run(["tar", "--owner=0", "--group=0", "-C", str(root), "-cf", str(out / "tree.tar"), "."], check=True)


if __name__ == "__main__":
    main()
