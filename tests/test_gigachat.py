import io
import json
import urllib.error
import uuid

import pytest

from sverka import agent, gigachat
from sverka.api import Api
from sverka.storage import Storage


def test_oauth_refresh_and_model_listing(monkeypatch):
    monkeypatch.setattr(gigachat.time, "time", lambda: 1_800_000_000)
    client = gigachat.GigaChatClient("test-key")
    requests = []
    responses = iter([
        {"access_token": "first", "expires_at": 1_800_001_800_000},
        401,
        {"access_token": "second", "expires_at": 1_800_001_800},
        {"data": [{"id": "GigaChat"}, {"id": "Embeddings"}]},
        {"data": [{"id": "GigaChat-3-Ultra"}]},
    ])

    def open_request(request, timeout):
        requests.append(request)
        answer = next(responses)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "Rejected", {}, io.BytesIO())
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr(client._opener, "open", open_request)
    assert client.models() == ["GigaChat"]
    assert client.models() == ["GigaChat-3-Ultra"]
    assert [r.full_url for r in requests] == [gigachat.OAUTH_URL, gigachat.API_URL + "/models",
                                            gigachat.OAUTH_URL, gigachat.API_URL + "/models",
                                            gigachat.API_URL + "/models"]
    assert [r.get_header("Authorization") for r in requests] == [
        "Basic test-key", "Bearer first", "Basic test-key", "Bearer second", "Bearer second",
    ]
    assert requests[0].data == b"scope=GIGACHAT_API_PERS"
    first, second = [uuid.UUID(requests[i].get_header("Rquid")) for i in [0, 2]]
    assert first.version == second.version == 4 and first != second


def test_oauth_refresh_before_expiry(monkeypatch):
    now = [1_800_000_000]
    monkeypatch.setattr(gigachat.time, "time", lambda: now[0])
    client = gigachat.GigaChatClient("test-key")
    replies = iter(["first", "second"])
    monkeypatch.setattr(client, "_json", lambda *_: {"access_token": next(replies), "expires_at": now[0]+300})
    assert client.access_token() == "first"
    now[0] += 239
    assert client.access_token() == "first"
    now[0] += 1
    assert client.access_token() == "second"


def test_provider_uses_gigachat_schema_and_key_stays_out_of_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    storage = Storage(str(tmp_path))
    api = Api(storage)
    calls = []

    class Client:
        def request(self, path, body, timeout):
            calls.append((path, body, timeout))
            return {"choices": [{"message": {"content": '{"ok": true}'}}]}

    def client_for(settings):
        assert settings["gigachat_key"] == "temporary-key"
        return Client()

    monkeypatch.setattr(gigachat, "client_for", client_for)
    saved = api.save_settings({"provider": "gigachat", "gigachat_key": "temporary-key",
                               "gigachat_model": "GigaChat-3-Ultra"})
    assert saved["data"]["gigachat_key_configured"]
    assert "gigachat_key" not in api.bootstrap()["data"]["settings"]
    assert "temporary-key" not in (tmp_path / "settings.json").read_text()
    assert api.agent_state()["data"]["found"]
    assert Api(storage).agent_state()["data"]["found"]
    assert api.test_agent({}) == {"ok": True, "data": "GigaChat отвечает."}
    path, body, timeout = calls[0]
    assert path == "/chat/completions" and timeout == 120
    assert body["model"] == "GigaChat-3-Ultra"
    assert body["response_format"]["schema"]["properties"] == {"ok": {"type": "boolean"}}
    assert body["response_format"]["strict"] is True
    assert [message["role"] for message in body["messages"]] == ["system", "user"]


def test_error_details_stay_out_of_provider_error(monkeypatch):
    client = gigachat.GigaChatClient("test-key")

    def unauthorized(*_args, **_kwargs):
        raise urllib.error.HTTPError(gigachat.OAUTH_URL, 401, "Rejected", {}, io.BytesIO(b"private"))

    monkeypatch.setattr(client._opener, "open", unauthorized)
    monkeypatch.setattr(gigachat, "client_for", lambda _: client)
    with pytest.raises(agent.AgentError, match="Проверьте ключ и тип доступа") as failure:
        agent.make_provider({"provider": "gigachat"}).ask("Правила", "Вопрос", {})
    assert "private" not in str(failure.value)


def test_tls_context_failure_is_distinct_from_invalid_pem(monkeypatch, tmp_path):
    with pytest.raises(gigachat.GigaChatError, match="Проверьте путь и формат"):
        gigachat.GigaChatClient("test-key", ca_file=str(tmp_path / "missing.pem"))

    def broken_context():
        raise FileNotFoundError("TLS runtime")

    monkeypatch.setattr(gigachat.ssl, "create_default_context", broken_context)
    with pytest.raises(gigachat.GigaChatError, match="Не удалось создать защищённое соединение"):
        gigachat.GigaChatClient("test-key")



def test_saved_gigachat_key_does_not_override_local_provider(tmp_path, monkeypatch):
    from sverka.api import Api
    from sverka.pipeline import BatchLLMClient
    from sverka.storage import Storage
    from sverka.universal_agent import ask_universal_chat

    storage = Storage(tmp_path / "profile")
    storage.save_gigachat_key("synthetic-key")
    storage.save_settings({"provider": "local", "local_model": "test-model"})
    settings = Api(storage)._provider_settings()
    assert not settings["gigachat_key"]
    old_settings = {**settings, "gigachat_key": "synthetic-key"}
    assert BatchLLMClient(old_settings).mode == "local"

    def fake_local(self, *args):
        return {"answer": "Локальная модель"}

    def forbid_cloud(*args):
        raise AssertionError("Локальный режим обратился к облачной модели")

    monkeypatch.setattr(agent.LocalProvider, "ask", fake_local)
    monkeypatch.setattr(gigachat, "client_for", forbid_cloud)
    assert ask_universal_chat({}, "Проверка", old_settings) == "Локальная модель"
