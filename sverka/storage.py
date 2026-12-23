"""Настройки, история проверок и подтверждённые замены. Всё хранится на этом компьютере.

Исходные документы не копируются: в истории лежат пути к ним, контрольные суммы
и прочитанные строки, чтобы отчёт открывался, даже если файл переместили.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from .gigachat import DEFAULT_MODEL, DEFAULT_SCOPE

DEFAULT_SETTINGS = {
    "provider": "gigachat", "codex_path": "", "codex_model": "", "effort": "medium",
    "local_url": "http://localhost:11434/v1", "local_model": "", "local_key": "", "timeout": 600,
    "gigachat_model": DEFAULT_MODEL, "gigachat_scope": DEFAULT_SCOPE, "gigachat_ca_file": "",
    "zoom": 100, "setup_done": False,
}
HISTORY_LIMIT = 50


def new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def file_hash(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _data_home() -> str:
    if os.name == "nt":
        return os.environ.get("LOCALAPPDATA") or str(Path.home())
    return os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")


class Storage:
    def __init__(self, root: str | None = None):
        base = root or os.environ.get("SVERKA_HOME") or os.path.join(_data_home(), "SverkaEOM")
        self.root = Path(base)
        self.history = self.root / "history"
        self.history.mkdir(parents=True, exist_ok=True)

    def _read(self, path: Path, fallback):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return fallback
        except (OSError, ValueError):
            # повреждённый файл не перезаписываем молча: сохраняем копию
            try:
                path.replace(path.with_suffix(".broken"))
            except OSError:
                pass
            return fallback

    def _write(self, path: Path, data) -> None:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, path)

    def settings(self) -> dict:
        return {**DEFAULT_SETTINGS, **self._read(self.root / "settings.json", {})}

    def save_settings(self, values: dict) -> dict:
        clean = {k: values[k] for k in DEFAULT_SETTINGS if k in values}
        merged = {**self.settings(), **clean}
        self._write(self.root / "settings.json", merged)
        return merged

    def load_gigachat_key(self) -> str:
        path = self.root / "gigachat.key"
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def save_gigachat_key(self, key: str) -> None:
        path = self.root / "gigachat.key"
        clean = (key or "").strip()
        if not clean:
            path.unlink(missing_ok=True)
            return
        temporary = path.with_suffix(".tmp")
        temporary.write_text(clean, encoding="utf-8")
        if os.name != "nt":
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
        os.replace(temporary, path)
        if os.name != "nt":
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass

    def _record_path(self, record_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f\-]{10,40}", record_id or ""):
            raise ValueError("Неверный номер проверки.")
        return self.history / f"{record_id}.json"

    def save(self, record: dict) -> None:
        record["updated"] = now()
        self._write(self._record_path(record["id"]), record)
        for old in sorted(self.history.glob("*.json"), reverse=True)[HISTORY_LIMIT:]:
            old.unlink(missing_ok=True)

    def load(self, record_id: str) -> dict | None:
        return self._read(self._record_path(record_id), None)

    def delete(self, record_id: str) -> None:
        self._record_path(record_id).unlink(missing_ok=True)

    def list(self) -> list:
        entries = []
        for path in sorted(self.history.glob("*.json"), reverse=True):
            record = self._read(path, None)
            if not record:
                continue
            if record.get("kind") == "universal":
                files_map = {f["id"]: f["name"] for f in record.get("universal_files", [])}
            else:
                files_map = {k: Path(v["path"]).name for k, v in (record.get("files") or {}).items()}
            entries.append({
                "id": record["id"], "kind": record.get("kind", "eom"),
                "object": record["object"], "created": record["created"],
                "updated": record["updated"], "counts": record.get("counts", {}),
                "files": files_map,
                "decisions": len(record.get("decisions", [])),
            })
        return entries

    def replacements(self) -> list:
        return self._read(self.root / "replacements.json", [])

    def remember(self, entry: dict) -> None:
        self._write(self.root / "replacements.json", self.replacements() + [entry])

    def forget(self, decision_id: str) -> None:
        self._write(self.root / "replacements.json",
                    [r for r in self.replacements() if r.get("decision") != decision_id])
