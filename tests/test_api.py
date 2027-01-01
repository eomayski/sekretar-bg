"""Тестове за API-то и опашката — SQLite във временна папка, LLM-заглушки."""

import json
from urllib.parse import unquote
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
        self._progress(етап="пише", токени=120, мислене=100)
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
    # Напредъкът остава в задачата; очакваните токени са по дължината на транскрипта.
    progress = meeting["jobs"][0]["progress"]
    assert progress["етап"] == "пише" and progress["токени"] == 120 and progress["опит"] == 1
    assert progress["очаквани"] == round(progress["знаци"] * 0.6)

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
    transcript = client.get(f"/meetings/{meeting['id']}/transcript").json()["transcript"]
    assert client.put(f"/meetings/{meeting['id']}/transcript", json=transcript).status_code == 409


def test_запазването_презаписва_само_последната_редакция(env) -> None:
    client, factory = env
    meeting = _upload(client)
    while jobs.run_once(factory, HANDLERS):
        pass
    url = f"/meetings/{meeting['id']}/protocol"

    def save(text: str, opened: dict | None = None) -> dict:
        protocol = client.get(url).json()["protocol"]
        protocol["точки"][0]["обсъждане"] = text
        params = {"base": opened["version"], "saved_at": opened["created_at"]} if opened else {}
        response = client.put(url, json=protocol, params=params)
        return response.json() if response.status_code == 200 else {"status": response.status_code}

    machine = client.get(url).json()
    protocol = machine["protocol"]
    added = {**protocol["точки"][0], "номер": 9, "заглавие": "Извън дневния ред"}
    count = client.get("/meetings").json()[0]["points"]
    assert count == len(meeting["agenda"]) == len(protocol["точки"])
    client.put(url, json={**protocol, "точки": [*protocol["точки"], added]})
    assert client.get("/meetings").json()[0]["points"] == count + 1  # по протокола, не по дневния ред
    client.delete(f"{url}/3")
    first = save("едно", machine)
    assert (first["version"], first["kind"]) == (3, "редакция")  # написаното от модел остава
    second = save("две", first)
    assert second["version"] == 3 and second["protocol"]["точки"][0]["обсъждане"] == "две"
    assert save("друг прозорец", first) == {"status": 409}
    assert client.get(url).json()["protocol"]["точки"][0]["обсъждане"] == "две"
    assert save("три")["version"] == 4  # „нова редакция“
    assert save("от стара версия", second)["version"] == 5
    texts = [client.get(f"{url}?version={n}").json()["protocol"]["точки"][0]["обсъждане"] for n in (3, 4, 5)]
    assert texts == ["две", "три", "от стара версия"]
    # Номерата на останалите не се сменят.
    assert [v["version"] for v in client.delete(f"{url}/4").json()["versions"]] == [1, 2, 3, 5]
    assert client.delete(f"{url}/4").status_code == 404
    last = client.get(url).json()
    client.post(f"{url}/5/approve")
    assert client.delete(f"{url}/3").status_code == 409
    assert save("късно", last) == {"status": 409}


def test_чернова_се_изтрива_а_редакцията_помни_текста_на_модела(env) -> None:
    client, factory = env
    id = _upload(client)["id"]
    url = f"/meetings/{id}/protocol"
    assert client.delete(f"{url}/1").status_code == 404
    while jobs.run_once(factory, HANDLERS):
        pass
    written = client.get(url).json()  # версия 2, от модела
    with factory() as s:
        s.get(db.Meeting, id).versions[1].review = [{"вид": "второ мнение", "причина": "п"}]
        s.commit()
    edited = {**written["protocol"], "орган": "Друг съвет"}
    client.put(url, json=edited)
    client.put(url, json=edited)
    versions = client.delete(f"{url}/2").json()["versions"]
    assert [(v["version"], v["source"]) for v in versions] == [(1, True), (3, True), (4, False)]
    assert client.get(f"{url}?version=3").json()["review"][0]["вид"] == "второ мнение"
    # Изтрие ли се и тя, наследството минава към следващата.
    versions = client.delete(f"{url}/3").json()["versions"]
    assert [(v["version"], v["source"]) for v in versions] == [(1, True), (4, True)]
    with factory() as s:
        assert jobs.machine_draft(s.get(db.Meeting, id)).model_dump(mode="json") == written["protocol"]
        jobs.enqueue(s, s.get(db.Meeting, id), jobs.ВТОРО_МНЕНИЕ)
        s.commit()
    assert client.delete(f"{url}/1").status_code == 409  # върви задача
    with factory() as s:
        s.query(db.Job).delete()
        s.commit()
    assert len(client.delete(f"{url}/1").json()["versions"]) == 1
    assert client.delete(f"{url}/4").status_code == 409  # последната остава
    assert client.get(url).json()["protocol"]["орган"] == "Друг съвет"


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


def test_поправка_и_изтегляне_на_транскрипта(env, tmp_path: Path) -> None:
    client, factory = env
    meeting = _upload(client)
    url = f"/meetings/{meeting['id']}/transcript"
    original = client.get(url).json()["transcript"]
    edited = json.loads(json.dumps(original))
    edited["turns"][0]["speaker"] = "Иван Петров"
    edited["turns"][0]["text"] = "Поправен текст."
    saved = client.put(url, json=edited).json()
    assert saved["transcript"]["turns"][0]["text"] == "Поправен текст."
    assert saved["edited_at"] is not None

    client.put(url, json=edited)  # втора поправка — първият изход на ASR остава
    with factory() as session:
        stored = session.get(db.Meeting, meeting["id"]).transcript
        assert stored.original["turns"][0]["text"] == original["turns"][0]["text"]

    txt = client.get(f"{url}/download?format=txt")
    assert txt.headers["content-type"].startswith("text/plain")
    assert "Иван Петров: Поправен текст." in txt.text
    assert "attachment" in txt.headers["content-disposition"]
    assert "-->" in client.get(f"{url}/download?format=srt").text
    docx = client.get(f"{url}/download?format=docx")
    assert docx.content[:2] == b"PK"  # zip
    assert client.get(f"{url}/download?format=pdf").status_code == 422

    # Старата база без новите колони се допълва при отваряне.
    engine = db.make_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with engine.begin() as connection:
        from sqlalchemy import text
        connection.execute(text("ALTER TABLE transcripts DROP COLUMN original"))
    engine.dispose()
    db.make_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")


def test_очакваните_токени_са_по_предишната_чернова(env) -> None:
    client, factory = env
    _upload(client)
    while jobs.run_once(factory, HANDLERS):
        pass
    second = _upload(client)
    while jobs.run_once(factory, HANDLERS):
        pass
    first_progress = client.get("/meetings").json()[1]["jobs"][0]["progress"]
    progress = client.get(f"/meetings/{second['id']}").json()["jobs"][0]["progress"]
    assert progress["очаквани"] == round(progress["знаци"] * 120 / first_progress["знаци"])


def test_напредъкът_се_натрупва_през_частите(monkeypatch) -> None:
    seen: list[dict] = []
    monkeypatch.setattr(jobs, "report_progress", seen.append)
    parts = jobs._Parts()
    parts.part(1, 2)
    parts({"етап": "мисли", "токени": 100, "мислене": 100})
    parts({"етап": "пише", "токени": 300, "мислене": 200})
    parts.part(2, 2)
    parts({"етап": "чака модела", "токени": 0, "мислене": 0, "опит": 1})
    parts({"етап": "мисли", "токени": 50, "мислене": 50})
    assert seen[-1] == {"етап": "мисли", "токени": 350, "мислене": 250}
    assert {"част": 2, "части": 2} in seen


def test_проверените_забележки_остават_след_запис(env) -> None:
    client, factory = env
    meeting = _upload(client)
    while jobs.run_once(factory, HANDLERS):
        pass
    url = f"/meetings/{meeting['id']}/protocol"
    client.put(url, json=client.get(url).json()["protocol"])
    with factory() as session:
        version = session.get(db.Meeting, meeting["id"]).versions[-1]
        number = version.version
        version.warnings = ["Точка 1: преслушайте [00:01] А", "Точка 1, решение 1: гласували са 9"]
        session.commit()

    def mark(warning: str, done: bool):
        return client.put(f"{url}/{number}/checked", json={"warning": warning, "done": done})

    assert client.get(url).json()["checked"] == []
    assert mark("няма такава", True).status_code == 404
    first = "Точка 1: преслушайте [00:01] А"
    assert mark(first, True).json() == [first]
    assert mark(first, True).json() == [first]
    assert client.get(url).json()["checked"] == [first]
    assert mark(first, False).json() == []


def test_провереното_важи_само_за_същата_забележка() -> None:
    checked = ["Точка 2: преслушайте [00:01] А", "Точка 2, решение 1: гласували са 9"]
    # Точка 2 е станала точка 1: мястото с час се познава, решението може да е друго.
    now = ["Точка 1: преслушайте [00:01] А", "Точка 1, решение 1: гласували са 9", "Точка 1: преслушайте [00:02] А"]
    assert jobs.keep_checked(checked, now) == [now[0]]
    assert jobs.keep_checked(checked, checked) == checked
    assert jobs.keep_checked(None, now) == []


def test_записът_пренася_проверените_а_новата_чернова_не(env) -> None:
    client, factory = env
    meeting = _upload(client)
    while jobs.run_once(factory, HANDLERS):
        pass
    with factory() as session:
        found = session.get(db.Meeting, meeting["id"])
        protocol = jobs.Протокол.model_validate(found.versions[-1].data)
        warnings = ["Точка 1: преслушайте [00:01] А", "Точка 1: преслушайте [00:02] Б"]
        first = jobs.save_edit(session, found, protocol, warnings)
        session.commit()
        assert first.checked == []
        first.checked = warnings[:1]
        session.commit()
        session.refresh(found)
        same = jobs.save_edit(session, found, protocol, warnings, first.version, first.created_at)
        assert same is first and same.checked == warnings[:1]
        session.commit()
        session.refresh(found)
        assert jobs.save_edit(session, found, protocol, warnings).checked == warnings[:1]
        assert not jobs.add_version(session, found, "чернова", protocol, warnings=warnings).checked


def test_изтегляне_на_протокола(env) -> None:
    client, factory = env
    meeting = _upload(client)
    url = f"/meetings/{meeting['id']}"
    assert client.get(f"{url}/protocol/download").status_code == 404
    while jobs.run_once(factory, HANDLERS):
        pass
    assert client.get(url).json()["details"]["номер"] == ""
    details = {**client.get(url).json()["details"], "номер": " 20/а "}
    assert client.put(f"{url}/details", json=details).json()["номер"] == "20/а"
    assert client.get(url).json()["details"]["номер"] == "20/а"
    response = client.get(f"{url}/protocol/download", params={"scope": "решения"})
    assert response.status_code == 200 and response.content[:2] == b"PK"
    assert unquote(response.headers["content-disposition"]).endswith(f"протокол-20-а-{meeting['date']}-решения-проект.docx")
    assert client.get(f"{url}/protocol/download", params={"scope": "друго"}).status_code == 422


def test_версия_за_публикуване(env) -> None:
    import io

    from docx import Document

    client, factory = env
    meeting = _upload(client)
    url = f"/meetings/{meeting['id']}/protocol"
    data = json.loads(_протокол("Дойде Румен Петков от съда."))
    with factory() as session:
        session.add(db.ProtocolVersion(meeting_id=meeting["id"], version=1, kind="редакция", data=data, warnings=[]))
        session.commit()

    def text(query: str) -> str:
        reply = client.get(f"{url}/download{query}")
        assert reply.status_code == 200
        return "\n".join(p.text for p in Document(io.BytesIO(reply.content)).paragraphs)

    assert "Дойде Румен Петков" in text("") and "Дойде Р.П. от съда" in text("?public=true")
    row = next(r for r in client.get(f"{url}/names").json() if r["име"] == "Румен Петков")
    assert row["става"] == "Р.П." and row["съкратено"] and row["избор"] is None
    for always, where in ((False, "заседание"), (True, "организация")):
        rows = client.put(f"{url}/names", json={"име": "Румен Петков", "избор": "пълно", "винаги": always}).json()
        assert next(r for r in rows if r["име"] == "Румен Петков")["избор"] == where
        assert "Дойде Румен Петков" in text("?public=true")
    client.put(f"{url}/names", json={"име": "Румен Петков", "избор": None})
    assert "Дойде Р.П." in text("?public=true")
    assert "Румен Петков" in json.dumps(client.get(url).json()["protocol"], ensure_ascii=False)
