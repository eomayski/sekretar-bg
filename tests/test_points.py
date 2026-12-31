"""Точките на готов протокол, определени наново: нищо от текста не се губи или променя."""

import json

import pytest
from fastapi.testclient import TestClient

from sekretar import db, jobs
from sekretar.api import _agenda, create_app
from sekretar.llm import LlmClient, LlmError
from sekretar.points import find_points, move_to_points
from sekretar.schema import Протокол
from sekretar.transcript import Transcript

РЕПЛИКИ = [
    ("Марчев", "Преминаваме към точка първа доклад на председателя."),
    ("Марчев", "Изчерпахме точка първа. Точка втора е правни въпроси."),
    ("Братоев", "Следващият въпрос е законът за потребителите."),
    ("Марчев", "Който е за моля да гласува приема се."),
    ("Марчев", "Продължаваме с останалата част от точка втора."),
]


def _transcript() -> Transcript:
    words, turns = [], []
    for n, (who, text) in enumerate(РЕПЛИКИ):
        start = n * 60.0
        words += [{"word": w, "start": start + i, "end": start + i + 0.5, "conf": 0.9} for i, w in enumerate(text.split())]
        turns.append({"speaker": who, "start": start, "end": start + 50, "text": text})
    return Transcript.model_validate({"words": words, "turns": turns})


def _протокол() -> Протокол:
    def изказване(*n):
        return {"час": f"0{n[0]}:00", "говорител": РЕПЛИКИ[n[0]][0], "резюме": "\n".join(РЕПЛИКИ[i][1] for i in n)}
    return Протокол.model_validate({
        "вид": "стенографски", "орган": "Съвет", "дата": "2026-11-26", "присъстващи": ["Марчев"], "отсъстващи": [],
        "точки": [
            {"номер": 1, "заглавие": "Доклад", "обсъждане": "", "добавена": True, "изказвания": [изказване(0, 1)]},
            {"номер": 2, "заглавие": "Потребители", "обсъждане": "", "добавена": True,
             "изказвания": [изказване(2), изказване(3, 4)],
             "решения": [{"текст": "Приема закона.", "номер": "17", "час": "03:00",
                          "гласуване": {"за": 2, "поименно": {"за": ["Марчев", "Братоев"]}}}]},
        ]})


class _Client(LlmClient):
    def __init__(self, *начала, решения=()):
        self.answer = json.dumps({"начала": list(начала), "решения": list(решения)}, ensure_ascii=False)
        self.asked = ""

    def chat(self, system, user):
        self.asked = user
        return self.answer


ДОКЛАД = {"точка": 1, "откъс": 0, "заглавие": "Доклад"}
ПРАВНИ = {"точка": 2, "откъс": 1, "заглавие": "Правни въпроси", "основание": "Точка втора е правни въпроси"}


def _redo(client, agenda=(), протокол=None):
    протокол, t = протокол or _протокол(), _transcript()
    return move_to_points(протокол, find_points(client, протокол, t, list(agenda)), t, list(agenda))


def test_statements_and_decisions_move_unchanged():
    client = _Client(ДОКЛАД, ПРАВНИ)
    after, warnings = _redo(client)
    assert "#1 [01:00] Марчев: Изчерпахме" in client.asked  # редът вътре в изказването има свой час
    assert [(т.номер, т.заглавие, т.добавена) for т in after.точки] == [(1, "Доклад", True), (2, "Правни въпроси", True)]
    assert [(и.час, и.говорител) for и in after.точки[1].изказвания] == [("01:00", "Марчев"), ("02:00", "Братоев"), ("03:00", "Марчев")]
    said = [line for т in after.точки for и in т.изказвания for line in и.резюме.split("\n")]
    assert said == [text for _, text in РЕПЛИКИ]
    assert after.точки[0].решения == [] and after.точки[1].решения == _протокол().точки[1].решения
    assert after.точки[1].основание and warnings == []


def test_vote_where_a_point_starts_belongs_to_the_previous_one():
    нова = {"точка": 3, "откъс": 3, "заглавие": "Разни"}
    after, warnings = _redo(_Client(ДОКЛАД, ПРАВНИ, нова))
    assert [len(т.решения) for т in after.точки] == [0, 1, 0]
    assert len(warnings) == 1 and warnings[0].startswith("Точка 3: [03:00]")  # няма думи, с които е обявена
    vote = {"точка": 3, "откъс": 3, "текст": "Приема закона."}
    assert [len(т.решения) for т in _redo(_Client(ДОКЛАД, ПРАВНИ, нова, решения=[vote]))[0].точки] == [0, 0, 1]


def test_agenda_given_later_is_followed():
    after, _ = _redo(_Client({"точка": 1, "откъс": 0}, {"точка": 2, "откъс": 1}), ["Доклад на председателя", "Правни въпроси", "Други"])
    assert [(т.заглавие, т.добавена) for т in after.точки] == [
        ("Доклад на председателя", False), ("Правни въпроси", False), ("Други", False)]
    assert after.точки[2].обсъждане == "Не е обсъждана в записа."


def test_edited_text_and_undated_decision_are_kept():
    протокол = _протокол()
    протокол.точки[0].изказвания[0].резюме = "Точка първа.\nРед на секретаря.\nИзчерпахме точка първа. Точка втора е правни въпроси."
    протокол.точки[0].обсъждане = "Бележка."
    протокол.точки[1].решения[0].час = None
    after, _ = _redo(_Client(ДОКЛАД, {**ПРАВНИ, "откъс": 2}), протокол=протокол)
    assert after.точки[0].изказвания[0].резюме == "Точка първа.\nРед на секретаря."
    assert after.точки[1].изказвания[0].час == "01:00" and len(after.точки[1].решения) == 1
    assert "Бележка." in after.точки[0].обсъждане + after.точки[1].обсъждане


def test_no_answer_changes_nothing():
    with pytest.raises(LlmError, match="не е променен"):
        _redo(_Client())


def test_agenda_text_keeps_subpoints_with_their_point():
    assert _agenda("1. Доклад\n2. Правни въпроси.\n2.1. Мониторинг;\n2.2. Искания;\n3. Други") == [
        "Доклад", "Правни въпроси: 2.1. Мониторинг; 2.2. Искания", "Други"]
    assert _agenda("Доклад\n\n2 млн. лева за ремонт") == ["Доклад", "2 млн. лева за ремонт"]


def test_job_makes_a_new_edit_and_keeps_the_old_versions(tmp_path):
    factory = db.make_session_factory(db.make_engine(f"sqlite:///{(tmp_path / 't.db').as_posix()}"))
    api = TestClient(create_app(factory, tmp_path / "records"))
    api.post("/organizations", json={"slug": "o", "name": "Съвет", "glossary": ""})
    with factory() as s:
        meeting = db.Meeting(organization=s.query(db.Organization).one(), date="2026-11-26", agenda=[], present=[],
                             absent=[], recording_path="x", status="за преглед")
        s.add(meeting)
        s.flush()
        jobs.save_transcript(s, meeting, _transcript().model_dump())
        jobs.add_version(s, meeting, "чернова", _протокол())
        s.commit()
        id = meeting.id
    assert api.put(f"/meetings/{id}/agenda", json={"agenda": "1. Доклад\n2. Правни въпроси"}).json()["agenda"] == ["Доклад", "Правни въпроси"]
    assert api.post(f"/meetings/{id}/points").json()["kind"] == jobs.ТОЧКИ
    assert api.post(f"/meetings/{id}/points").status_code == 409
    assert api.put(f"/meetings/{id}/agenda", json={"agenda": ""}).status_code == 409
    client = _Client({"точка": 1, "откъс": 0}, {"точка": 2, "откъс": 1})
    assert jobs.run_once(factory, {jobs.ТОЧКИ: lambda s, m: jobs.redo_points_meeting(s, m, client=client)})
    meeting = api.get(f"/meetings/{id}").json()
    assert meeting["status"] == "за преглед", meeting["jobs"]
    assert [v["kind"] for v in meeting["versions"]] == ["чернова", "редакция"]
    old, new = (api.get(f"/meetings/{id}/protocol?version={v}").json()["protocol"] for v in (1, 2))
    assert [т["заглавие"] for т in old["точки"]] == ["Доклад", "Потребители"]
    assert [т["заглавие"] for т in new["точки"]] == ["Доклад", "Правни въпроси"] and len(new["точки"][1]["решения"]) == 1


def test_added_point_between_two_parts_of_another_is_its_subpoint():
    нова = {"точка": 3, "откъс": 2, "заглавие": "Потребители"}
    vote = {"точка": 3, "откъс": 3, "текст": "Приема закона."}
    after, warnings = _redo(_Client(ДОКЛАД, ПРАВНИ, нова, {"точка": 2, "откъс": 4}, решения=[vote]))
    assert [т.заглавие for т in after.точки] == ["Доклад", "Правни въпроси"] and len(after.точки[1].решения) == 1
    assert len(warnings) == 1 and warnings[0].startswith("Точка 2: [02:00] „Потребители“ е обявено")
    # Точка от зададения дневен ред остава, дори да е разгледана по средата на друга.
    after, warnings = _redo(_Client(*({"точка": т, "откъс": о} for т, о in [(1, 0), (2, 1), (3, 2), (2, 4)])),
                            ["Доклад", "Правни въпроси", "Потребители"])
    assert [len(т.изказвания) for т in after.точки] == [1, 2, 2] and warnings == []
