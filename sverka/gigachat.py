"""Прямое подключение к GigaChat API с автоматическим обновлением токена."""
from __future__ import annotations

import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
API_URL = "https://api.giga.chat/v1"
DEFAULT_SCOPE = "GIGACHAT_API_PERS"
SCOPES = (DEFAULT_SCOPE, "GIGACHAT_API_B2B", "GIGACHAT_API_CORP")
DEFAULT_MODEL = "GigaChat-3-Ultra"
_client_lock = threading.Lock()
_current_client = None


class GigaChatError(Exception):
    """Безопасное для интерфейса сообщение об ошибке GigaChat."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def clean_key(raw: str) -> str:
    """Очищает ключ авторизации от случайных пробелов, переносов и префикса 'Basic '."""
    text = (raw or "").strip()
    if text.lower().startswith("basic "):
        text = text[6:].strip()
    return "".join(text.split())


class GigaChatClient:
    def __init__(self, key: str, scope: str = DEFAULT_SCOPE, ca_file: str = ""):
        key = clean_key(key)
        if not key or not key.isascii() or any(ch.isspace() for ch in key):
            raise GigaChatError("Укажите ключ авторизации GigaChat из настроек проекта API.")
        if scope not in SCOPES:
            raise GigaChatError("Выберите тип доступа, указанный в проекте GigaChat API.")
        try:
            context = ssl.create_default_context()
        except (OSError, ValueError) as error:
            raise GigaChatError(
                "Не удалось создать защищённое соединение с GigaChat. Проверьте версию сборки программы."
            ) from error
        if ca_file:
            try:
                context.load_verify_locations(cafile=os.path.expanduser(ca_file))
            except (OSError, ValueError) as error:
                raise GigaChatError("Не удалось открыть PEM-файл сертификатов GigaChat. Проверьте путь и формат.") from error
        self._key, self._scope = key, scope
        self._opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=context))
        self._lock = threading.Lock()
        self._token = ""
        self._expires = 0.0

    def _json(self, request: urllib.request.Request, timeout: int) -> dict:
        try:
            with self._opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise GigaChatError(
                    "Не удалось проверить сертификат GigaChat. Укажите PEM-файл сертификатов Минцифры "
                    "или добавьте сертификаты в системное хранилище."
                ) from error
            raise GigaChatError("Нет связи с GigaChat или истекло время ожидания.") from error
        except ValueError as error:
            raise GigaChatError("GigaChat прислал ответ в неизвестном формате.") from error
        if not isinstance(result, dict):
            raise GigaChatError("GigaChat прислал ответ в неизвестном формате.")
        return result

    def access_token(self, timeout: int = 30) -> str:
        with self._lock:
            if self._token and time.time() + 60 < self._expires:
                return self._token
            request = urllib.request.Request(
                OAUTH_URL, urllib.parse.urlencode({"scope": self._scope}).encode("ascii"),
                {"Authorization": f"Basic {self._key}", "RqUID": str(uuid.uuid4()),
                 "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            )
            try:
                response = self._json(request, min(30, timeout))
            except urllib.error.HTTPError as error:
                code = error.code
                error.close()
                if code in (400, 401, 403):
                    raise GigaChatError("GigaChat отклонил авторизацию. Проверьте ключ и тип доступа.") from error
                raise GigaChatError(f"Не удалось получить токен GigaChat (HTTP {code}).") from error
            try:
                token = response["access_token"]
                expires = float(response["expires_at"])
                if expires > 10**11:
                    expires /= 1000
                if not isinstance(token, str) or not token or not time.time() < expires < float("inf"):
                    raise ValueError
            except (KeyError, TypeError, ValueError) as error:
                raise GigaChatError("GigaChat прислал некорректный токен доступа или срок его действия.") from error
            self._token, self._expires = token, expires
            return token

    def request(self, path: str, body: dict | None = None, timeout: int = 120) -> dict:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        for attempt in range(3):
            token = self.access_token(timeout)
            request = urllib.request.Request(
                API_URL + path, data, {"Authorization": f"Bearer {token}",
                                       "Accept": "application/json", "Content-Type": "application/json"},
            )
            try:
                return self._json(request, timeout)
            except GigaChatError as err:
                if "Нет связи с GigaChat" in str(err) and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise
            except urllib.error.HTTPError as error:
                code = error.code
                error.close()
                if code == 401 and attempt == 0:
                    with self._lock:
                        if self._token == token:
                            self._expires = 0.0
                    continue
                if code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                messages = {
                    400: "GigaChat отклонил запрос (HTTP 400). Возможно, слишком большой объём текста в одном шаге.",
                    401: "GigaChat отклонил токен доступа. Проверьте ключ и тип доступа.",
                    402: "Недостаточно доступных токенов GigaChat.",
                    403: "Проекту GigaChat не разрешён этот запрос или выбранная модель.",
                    404: "Выбранная модель GigaChat недоступна.",
                    413: "Запрос превысил лимит размера GigaChat (HTTP 413).",
                    429: "Превышен лимит запросов GigaChat. Повторите через несколько секунд.",
                }
                raise GigaChatError(messages.get(code, f"GigaChat вернул ошибку HTTP {code}.")) from error

    def models(self) -> list[str]:
        data = self.request("/models", timeout=30).get("data")
        if not isinstance(data, list):
            raise GigaChatError("GigaChat не вернул список моделей.")
        return sorted({model["id"] for model in data if isinstance(model, dict)
                       and isinstance(model.get("id"), str) and model["id"]
                       and "embedding" not in model["id"].lower()})


def client_for(settings: dict) -> GigaChatClient:
    global _current_client
    identity = (clean_key(settings.get("gigachat_key") or os.getenv("GIGACHAT_CREDENTIALS") or ""),
                settings.get("gigachat_scope") or DEFAULT_SCOPE,
                (settings.get("gigachat_ca_file") or os.getenv("GIGACHAT_CA_BUNDLE_FILE") or "").strip())
    with _client_lock:
        if _current_client is None or _current_client[0] != identity:
            _current_client = (identity, GigaChatClient(*identity))
        return _current_client[1]
