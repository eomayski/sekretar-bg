"""Тестове за общите настройки и избора за отделното заседание."""

import httpx
import pytest
from test_api import HANDLERS, _Draft, _upload, env  # noqa: F401 — env е fixture

from sekretar import api, db, jobs, settings
from sekretar.llm.server import ModelServer

BODY = {"base_url": "http://127.0.0.1:8888/v1", "draft_model": "qwen", "proofread_model": "gemma",
        "proofread": False, "asr_device": "cpu"}


def test_средата_важи_докато_няма_запазени(monkeypatch) -> None:
    assert settings.load().proofread is False and settings.load().asr_device == "auto"
    monkeypatch.setenv("SEKRETAR_PROOFREAD_MODEL", "gemma")
    monkeypatch.setenv("SEKRETAR_LLM_API_KEY", "от-средата")
    monkeypatch.setenv("SEKRETAR_ASR_DEVICE", "cuda")
    current = settings.load()
    assert (current.proofread, current.asr_device, current.key_source) == (True, "cuda", "среда")
    settings.save(**BODY)
    current = settings.load()
    assert (current.proofread, current.asr_device, current.draft_model) == (False, "cpu", "qwen")
    assert current.draft_client().model == "qwen" and current.proofread_client().api_key == "от-средата"


def test_ключът_не_се_връща(env) -> None:
    client, _ = env
    for response in (client.put("/settings", json={**BODY, "api_key": "sk-secret"}),
                     client.get("/settings")):
        assert response.status_code == 200
        assert response.json()["key_source"] == "настройки"
        assert "secret" not in response.text
    # Запазване без ключ не го маха; празен ключ го маха.
    client.put("/settings", json=BODY)
    assert settings.load().api_key == "sk-secret"
    client.put("/settings", json={**BODY, "api_key": ""})
    assert settings.load().api_key is None


def test_нов_адрес_не_получава_стария_ключ(monkeypatch) -> None:
    monkeypatch.setenv("SEKRETAR_LLM_API_KEY", "env-key")
    settings.save(**BODY, api_key="saved-key")
    changed = settings.save(**{**BODY, "base_url": "http://evil.example/v1"})
    assert changed.api_key is None and changed.key_source is None
    # Старият адрес пак ползва ключа от средата, но не и изтрития.
    assert settings.save(**BODY).api_key == "env-key"


@pytest.mark.parametrize("wrong", [
    {"base_url": "file:///etc/passwd"}, {"base_url": "127.0.0.1:8888"}, {"draft_model": " "}, {"api_key": "ключ"},
    {"asr_device": "tpu"},
])
def test_невалидни_настройки(env, wrong) -> None:
    client, _ = env
    assert client.put("/settings", json={**BODY, **wrong}).status_code == 422
    assert settings.load().draft_model == settings.DRAFT_MODEL_DEFAULT


def test_повреден_файл_не_издава_ключа(tmp_path) -> None:
    (tmp_path / "settings.json").write_text('{"api_key": "sk-secret", "proofread": "х"}', encoding="utf-8")
    with pytest.raises(ValueError, match="повреден") as caught:
        settings.load()
    assert "sk-secret" not in str(caught.value)


def test_проверка_на_връзката(env, monkeypatch) -> None:
    client, _ = env
    answer = {"code": 200}

    def server(request: httpx.Request) -> httpx.Response:
        if answer["code"] == 0:
            raise httpx.ConnectError("отказана")
        return httpx.Response(answer["code"], json={"data": [{"id": "qwen", "loaded": True, "quant": "Q4"}]})

    monkeypatch.setattr(api, "ModelServer", lambda url, key, _: ModelServer(
        url, key, httpx.Client(transport=httpx.MockTransport(server))))
    assert client.get("/settings/models").json() == [{"id": "qwen", "loaded": True}]
    for code, text in ((401, "ключа"), (0, "Няма връзка"), (500, "500")):
        answer["code"] = code
        response = client.get("/settings/models")
        assert response.status_code == 502 and text in response.json()["detail"]


@pytest.mark.parametrize(("common", "chosen", "expected"), [
    (True, None, True), (False, None, False), (True, False, False), (False, True, True),
])
def test_изборът_за_заседанието_е_пред_общия(env, common, chosen, expected) -> None:
    client, factory = env
    settings.save(**{**BODY, "proofread": common})
    meeting = _upload(client)
    assert meeting["options"] == {}
    handlers = {**HANDLERS, jobs.ЧЕРНОВА: lambda s, m: jobs.draft_meeting(s, m, client=_Draft())}
    with factory() as session:  # първата чернова не е предмет на теста
        session.query(db.Job).delete()
        session.commit()
    client.post(f"/meetings/{meeting['id']}/draft", json={"proofread": chosen})
    while jobs.run_once(factory, handlers):
        pass
    kinds = [v["kind"] for v in client.get(f"/meetings/{meeting['id']}").json()["versions"]]
    assert ("корекция" in kinds) == expected


def test_изборът_при_качване_се_пази(env) -> None:
    client, factory = env
    response = client.post(
        "/meetings", data={"organization": "sak", "date": "2026-03-31", "agenda": "Бюджет",
                           "proofread": "false", "asr_device": "cpu"},
        files={"recording": ("з.mp4", b"x", "video/mp4")})
    assert response.json()["options"] == {"proofread": False, "asr_device": "cpu"}


def test_черновата_иска_мислене_а_редакцията_го_изключва() -> None:
    from sekretar.verbatim import _without_thinking

    current = settings.load()
    client = current.draft_client()
    assert client.extra_body == {"chat_template_kwargs": {"enable_thinking": True}}
    asked = client.extra_body = {**client.extra_body, "reasoning_effort": "high"}  # както след load_for
    with _without_thinking(client):
        assert client.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert client.extra_body == asked
    assert current.proofread_client().extra_body == {}
