"""Тестове за API-то и опашката — SQLite във временна папка, LLM-заглушки."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sekretar import db, jobs
from sekretar.api import create_app
from sekretar.llm import LlmClient
from sekretar.schema import Протокол

FIXTURES = Path(__file__).parent / "fixtures"
AGENDA = (FIXTURES / "mock_meeting_agenda.txt").read_text(encoding="utf-8")


def _протокол(резюме: str = "Предлага корекция на бюджета.") -> str:
    return json.dumps({
        "орган": "Общински съвет", "дата": "2026-03-31", "присъстващи": [], "отсъстващи": [],
        "точки": [
            {"номер": 1, "заглавие": "Бюджет", "обсъждане": "Обсъдиха бюджета.",
             "изказвания": [{"час": "00:00", "говорител": "SPEAKER_00", "резюме": резюме}]},
            {"номер": 2, "заглавие": "Детска градина", "обсъждане": "Не е обсъждано."},
            {"номер": 3, "заглавие": "Разни", "обсъждане": "Не е обсъждано."},
        ],
    }, ensure_ascii=False)


class _Draft(LlmClient):
    def chat(self, system: str, user: str) -> str:
        return _протокол()


class _Proofread(LlmClient):
    """Поправя „Предлага“ → „Предложи“ (форма на същата дума — приема се)."""

    def chat(self, system: str, user: str) -> str:
        texts = json.loads(user)["текстове"]
        return json.dumps({"текстове": [
            {"id": t["id"], "текст": t["текст"].replace("Предлага", "Предложи")} for t in texts
        ]}, ensure_ascii=False)


HANDLERS = {
    jobs.ЧЕРНОВА: lambda s, m: jobs.draft_meeting(s, m, client=_Draft(), with_proofread=True),
    jobs.КОРЕКЦИЯ: lambda s, m: jobs.proofread_meeting(s, m, client=_Proofread()),
}


@pytest.fixture
def env(tmp_path: Path):
    factory = db.make_session_factory(db.make_engine(f"sqlite:///{(tmp_path / 't.db').as_posix()}"))
    client = TestClient(create_app(factory, tmp_path / "records"))
    client.post("/organizations", json={"slug": "sak", "name": "Общински съвет", "glossary": "Иван Петров"})
    return client, factory


def _upload(client: TestClient, with_transcript: bool = True) -> dict:
    files = {"recording": ("заседание.mp4", b"\x00video", "video/mp4")}
    if with_transcript:
        files["transcript"] = ("t.json", (FIXTURES / "mock_meeting.json").read_bytes(), "application/json")
    response = client.post(
        "/meetings",
        data={"organization": "sak", "date": "2026-03-31", "agenda": AGENDA, "present": "Иван Петров\n"},
        files=files,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_целият_поток_до_одобрение(env) -> None:
    client, factory = env
    meeting = _upload(client)
    assert meeting["status"] == "чернова чака"
    assert meeting["present"] == ["Иван Петров"]
    assert client.get(f"/meetings/{meeting['id']}/recording").content == b"\x00video"
    assert "turns" in client.get(f"/meetings/{meeting['id']}/transcript").json()["transcript"]

    while jobs.run_once(factory, HANDLERS):
        pass
    meeting = client.get(f"/meetings/{meeting['id']}").json()
    assert meeting["status"] == "за преглед"
    assert [(v["version"], v["kind"]) for v in meeting["versions"]] == [(1, "чернова"), (2, "корекция")]
    assert [j["status"] for j in meeting["jobs"]] == ["готова", "готова"]

    current = client.get(f"/meetings/{meeting['id']}/protocol").json()
    assert current["protocol"]["точки"][0]["изказвания"][0]["резюме"] == "Предложи корекция на бюджета."
    assert current["protocol"]["присъстващи"] == ["Иван Петров"]  # от входа, не от LLM-а
    assert [r["вид"] for r in current["review"]] == ["поправка"]
    first = client.get(f"/meetings/{meeting['id']}/protocol?version=1").json()
    assert first["protocol"]["точки"][0]["изказвания"][0]["резюме"] == "Предлага корекция на бюджета."

    edited = current["protocol"]
    edited["точки"][0]["обсъждане"] = "Обсъдиха корекцията на бюджета."
    saved = client.put(f"/meetings/{meeting['id']}/protocol", json=edited).json()
    assert (saved["version"], saved["kind"]) == (3, "редакция")

    assert client.post(f"/meetings/{meeting['id']}/protocol/2/approve").status_code == 409
    approved = client.post(f"/meetings/{meeting['id']}/protocol/3/approve").json()
    assert approved["approved"] is True
    assert client.get(f"/meetings/{meeting['id']}").json()["status"] == "одобрен"
    # След одобрение — нищо не се променя.
    assert client.put(f"/meetings/{meeting['id']}/protocol", json=edited).status_code == 409
    assert client.post(f"/meetings/{meeting['id']}/draft").status_code == 409


def test_без_транскрипт_чака_транскрипция(env) -> None:
    client, _ = env
    meeting = _upload(client, with_transcript=False)
    assert meeting["status"] == "транскрипция чака"
    assert [j["kind"] for j in meeting["jobs"]] == ["транскрипция"]
    assert client.get(f"/meetings/{meeting['id']}/transcript").status_code == 404


def test_грешка_в_задачата_и_повторение(env) -> None:
    client, factory = env
    meeting = _upload(client)

    def boom(session, m):
        jobs.add_version(session, m, "чернова", Протокол.model_validate_json(_протокол()))
        raise RuntimeError("LLM сървърът не отговаря")

    assert jobs.run_once(factory, {jobs.ЧЕРНОВА: boom})
    state = client.get(f"/meetings/{meeting['id']}").json()
    assert state["status"] == "грешка"
    assert state["jobs"][0]["error"] == "RuntimeError: LLM сървърът не отговаря"
    assert state["versions"] == []  # частичната работа е отменена

    job = client.post(f"/jobs/{state['jobs'][0]['id']}/retry").json()
    assert job["status"] == "чака"
    assert client.post(f"/jobs/{state['jobs'][0]['id']}/retry").status_code == 409
    while jobs.run_once(factory, HANDLERS):
        pass
    assert client.get(f"/meetings/{meeting['id']}").json()["status"] == "за преглед"


def test_recover_отбелязва_прекъснатите(env) -> None:
    client, factory = env
    meeting = _upload(client)
    with factory() as session:
        assert jobs.claim_next(session) is not None
    with factory() as session:
        assert jobs.recover(session) == 1
    state = client.get(f"/meetings/{meeting['id']}").json()
    assert state["status"] == "грешка" and state["jobs"][0]["status"] == "грешка"


def test_валидация_на_входа(env) -> None:
    client, _ = env
    files = {"recording": ("a.wav", b"x", "audio/wav")}
    bad_date = client.post("/meetings", data={"organization": "sak", "date": "31.03.2026", "agenda": "Т"}, files=files)
    assert bad_date.status_code == 422
    no_org = client.post("/meetings", data={"organization": "x", "date": "2026-03-31", "agenda": "Т"}, files=files)
    assert no_org.status_code == 404
    assert client.post("/organizations", json={"slug": "sak", "name": "Друг"}).status_code == 409
    assert client.get("/meetings/999").status_code == 404
