"""Външният модел: само по изричен избор, ключът остава при адреса си, отказите са обяснени."""

import json

import httpx
import pytest
from test_api import _upload, env  # noqa: F401 — env е fixture
from test_settings import BODY

from sekretar import db, jobs, settings
from sekretar.llm import AnthropicClient, LlmError, OpenAICompatClient
from sekretar.llm import client as client_module
from sekretar.llm.server import ModelServer
from sekretar.verbatim import _without_thinking

URL = "https://models.example/v1"
EXTERNAL = {"external_service": "other", "external_url": URL, "external_key": "ext-secret", "external_model": "big"}


def _client(*answers, seen=None, url=URL):
    """``answers`` — (код, тяло) подред; последният се повтаря."""
    answers = list(answers)

    def handler(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        code, body = answers.pop(0) if len(answers) > 1 else answers[0]
        return httpx.Response(code, json=body)

    return OpenAICompatClient(url, "big", "ext-secret", temperature=None, external=True,
                              http_client=httpx.Client(transport=httpx.MockTransport(handler)))


OK = (200, {"choices": [{"message": {"content": "готово"}, "finish_reason": "stop"}]})


@pytest.fixture
def waits(monkeypatch):
    result: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", result.append)
    return result


def test_only_common_fields_are_sent() -> None:
    seen: list = []
    client = _client(OK, seen=seen)
    client.chat("s", "u")
    with _without_thinking(client):
        client.chat("s", "u")
    assert [b["reasoning_effort"] for b in seen] == ["high", "low"]
    assert all(set(b) == {"model", "messages", "reasoning_effort"} for b in seen)


def test_openrouter_takes_the_effort_in_an_object() -> None:
    seen: list = []
    _client(OK, seen=seen, url="https://openrouter.ai/api/v1").chat("s", "u")
    assert seen[0]["reasoning"] == {"effort": "high"} and "reasoning_effort" not in seen[0]


def test_answer_in_parts_without_the_thinking() -> None:
    parts = [{"type": "thinking", "thinking": [{"type": "text", "text": "хм"}]}, {"type": "text", "text": "готово"}]
    assert _client((200, {"choices": [{"message": {"content": parts}}]})).chat("s", "u") == "готово"


@pytest.mark.parametrize("code", [400, 422])
def test_model_without_effort_is_asked_without_it(code) -> None:
    seen: list = []
    client = _client((code, [{"error": {"message": "unknown reasoning_effort"}}]), OK, seen=seen)
    assert client.chat("s", "u") == client.chat("s", "u") == "готово"
    assert ["reasoning_effort" in b for b in seen] == [True, False, False]


def test_waits_when_the_limit_is_reached(waits) -> None:
    busy = (429, {"error": {"message": "quota"}})
    assert _client(busy, busy, OK).chat("s", "u") == "готово" and waits == [5.0, 15.0]
    waits.clear()
    with pytest.raises(LlmError, match="Лимитът.*quota"):
        _client(busy).chat("s", "u")
    assert len(waits) == 4


@pytest.mark.parametrize(("code", "text"), [(401, "ключа"), (403, "ключа"), (404, "модела")])
def test_refusal_is_explained_without_the_key(waits, code, text) -> None:
    with pytest.raises(LlmError, match=text) as caught:
        _client((code, {"error": {"message": "bad key ext-secret"}})).chat("s", "u")
    assert "ext-secret" not in str(caught.value) and waits == []


def test_streaming_refusal_is_explained(waits) -> None:
    client = _client((401, {"error": {"message": "no"}}))
    client.on_progress = lambda fields: None
    with pytest.raises(LlmError, match="ключа"):
        client.chat("s", "u")


def test_key_is_write_only_bound_to_its_address_and_not_in_backups(env) -> None:
    client, _ = env
    answer = client.put("/settings", json={**BODY, **EXTERNAL})
    assert answer.json()["external_ready"] and _service(answer, "other")["key_set"] and "ext-secret" not in answer.text
    client.put("/settings", json=BODY)  # без тези полета — без промяна
    assert settings.load().external_key == "ext-secret"
    assert "ext-secret" not in settings._read().model_dump_json(exclude=settings.KEYS)
    moved = client.put("/settings", json={**BODY, "external_url": "https://evil.example/v1"})
    assert not _service(moved, "other")["key_set"] and not moved.json()["external_ready"]
    assert client.put("/settings", json={**BODY, "external_url": "http://evil.example"}).status_code == 422
    assert client.put("/settings", json={**BODY, "external_service": ""}).json()["external_service"] is None


def test_each_service_keeps_its_own_key_and_model(env) -> None:
    client, _ = env
    client.put("/settings", json={**BODY, "external_service": "gemini", "external_key": "g-key", "external_model": "flash"})
    answer = client.put("/settings", json={**BODY, "external_service": "claude"})
    assert not answer.json()["external_ready"] and answer.json()["external_name"] == "Anthropic Claude"
    client.put("/settings", json={**BODY, "external_key": "c-key", "external_model": "claude-opus-5-6"})
    claude = settings.load().external_client()
    assert isinstance(claude, AnthropicClient) and (claude.api_key, claude.model) == ("c-key", "claude-opus-5-6")
    # Адресът на позната услуга не се сменя, за да не отиде ключът другаде.
    client.put("/settings", json={**BODY, "external_service": "gemini", "external_url": "https://evil.example"})
    gemini = settings.load().external_client()
    assert (gemini.api_key, gemini.model) == ("g-key", "flash") and "googleapis.com" in gemini.base_url
    assert not _service(client.put("/settings", json={**BODY, "external_key": ""}), "gemini")["key_set"]
    assert settings.load().external["claude"].key == "c-key"
    assert client.put("/settings", json={**BODY, "external_service": "nope"}).status_code == 422


def _service(answer, id):
    return next(s for s in answer.json()["external_services"] if s["id"] == id)


def test_never_used_unless_chosen(env, monkeypatch) -> None:
    client, factory = env
    id = _upload(client)["id"]
    with factory() as session:
        session.query(db.Job).delete()
        session.commit()
    assert client.post(f"/meetings/{id}/draft", json={"external_draft": True}).status_code == 409  # не е настроен
    settings.save(**BODY, **EXTERNAL)
    monkeypatch.setattr(jobs, "_load_model", lambda c: c)
    with factory() as session:
        meeting = session.get(db.Meeting, id)
        assert [jobs._model_for(meeting, r).external for r in ("draft", "check")] == [False, False]
    assert client.post(f"/meetings/{id}/draft", json={"external_draft": True, "external_check": False}).status_code == 202
    with factory() as session:
        meeting = session.get(db.Meeting, id)
        draft, check = (jobs._model_for(meeting, r) for r in ("draft", "check"))
        assert (draft.external, draft.base_url, draft.api_key) == (True, URL, "ext-secret")
        assert (check.external, check.base_url) == (False, BODY["base_url"])
        assert jobs._model_name(draft) == "big (външен)"
        settings.save(**BODY, external_service="gemini", external_key="g", external_model="m")
        with pytest.raises(ValueError, match="сменена"):  # потвърдено е за друга услуга
            jobs._model_for(meeting, "draft")


def test_list_of_external_models(env, monkeypatch) -> None:
    client, _ = env
    assert client.get("/settings/models?external=true").status_code == 409
    settings.save(**BODY, **EXTERNAL)
    asked = []

    def server(url, key, _):
        asked.append((url, key))
        return ModelServer(url, key, httpx.Client(transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"data": [{"id": "models/big"}]}))))

    monkeypatch.setattr(settings, "ModelServer", server)
    assert client.get("/settings/models?external=true").json() == [{"id": "big", "loaded": None}]
    assert asked == [(URL, "ext-secret")]
