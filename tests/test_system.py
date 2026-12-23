"""Запуск чужих программ и защита исходной сметы: то, что в Windows и Linux делается по-разному."""
import os
import subprocess
import sys
import time

import pytest

from sverka import system
from sverka.api import Api
from sverka.storage import Storage


def test_hung_tool_is_stopped_with_its_children():
    child = "import time; time.sleep(60)"
    parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        system.run_tool([sys.executable, "-c", parent], b"", 2)
    assert time.monotonic() - started < 20


def test_tool_gets_input_and_returns_output():
    done = system.run_tool([sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"],
                           b"abc", 30)
    assert done.returncode == 0 and done.stdout == b"ABC"


def test_same_file_by_another_spelling(tmp_path):
    path = tmp_path / "Смета.xlsx"
    path.write_bytes(b"x")
    assert system.same_file(str(path), str(tmp_path / "." / "Смета.xlsx"))
    assert not system.same_file(str(path), str(tmp_path / "Другая.xlsx"))
    if os.name == "nt":
        assert system.same_file(str(path), str(path).upper())


def test_report_never_overwrites_estimate(tmp_path):
    estimate = tmp_path / "Смета.xlsx"
    estimate.write_bytes(b"original")

    class Fake:
        record = {"object": "объект"}

        def path(self, kind):
            return str(estimate)

        def export_report(self, path):
            raise AssertionError("отчёт записан поверх сметы")

    api = Api(Storage(str(tmp_path / "home")))
    api._session = Fake()
    other = str(tmp_path / "." / ("СМЕТА.XLSX" if os.name == "nt" else "Смета.xlsx"))
    answer = api.export_report(other)
    assert answer["ok"] is False and "не перезаписывается" in answer["error"]
    assert estimate.read_bytes() == b"original"


def test_codex_is_found_where_linux_installs_it(tmp_path, monkeypatch):
    monkeypatch.setattr(system, "WINDOWS", False)
    monkeypatch.setattr(system.shutil, "which", lambda name: None)
    monkeypatch.setattr(system.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(system.os, "access", lambda path, mode: os.path.isfile(path))
    for version in ("v9.1.0", "v22.0.0"):
        folder = tmp_path / ".nvm" / "versions" / "node" / version / "bin"
        folder.mkdir(parents=True)
        (folder / "codex").write_text("")
    assert "v22.0.0" in system.find_codex()


def test_bundled_libraries_are_not_passed_to_other_programs(monkeypatch):
    monkeypatch.setattr(system, "WINDOWS", False)
    monkeypatch.setattr(system.sys, "frozen", True, raising=False)
    monkeypatch.setattr(system.sys, "_MEIPASS", "/opt/app/_internal", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/app/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    monkeypatch.setenv("QT_PLUGIN_PATH", "/opt/app/_internal/plugins")
    monkeypatch.setenv("QT_SCALE_FACTOR", "1.5")
    env = system.clean_env()
    assert env["LD_LIBRARY_PATH"] == "/usr/local/lib"
    assert "QT_PLUGIN_PATH" not in env and env["QT_SCALE_FACTOR"] == "1.5"
