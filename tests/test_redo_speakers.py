"""Говорителите наново: предложения по гласа, прилагане само на избраното."""

import numpy as np
from test_api import _upload, env  # noqa: F401 — env е fixture

from sekretar import db, jobs
from sekretar.redo_speakers import Избор, changes, judge, rename_statements, rename_turns, speech_of
from sekretar.schema import СТЕНОГРАФСКИ, Протокол
from sekretar.transcript import Transcript, Turn, Word
from sekretar.voiceprints import save_library

А, Б, В = "Анна Колева", "Борис Илиев", "Вера Стоева"
NAMES, MATRIX = [А, Б], np.eye(2, 3)


def _transcript(*turns) -> Transcript:
    return Transcript(turns=[Turn(speaker=s, start=a, end=b, text=t) for s, a, b, t in turns])


def _протокол(*statements) -> Протокол:
    return Протокол.model_validate({
        "вид": СТЕНОГРАФСКИ, "орган": "Съвет", "дата": "2026-11-26", "присъстващи": [], "отсъстващи": [],
        "точки": [{"номер": 1, "заглавие": "Т", "обсъждане": "", "решения": [],
                   "изказвания": [{"час": ч, "говорител": г, "резюме": т} for ч, г, т in statements]}]})


def _v(*values):
    v = np.array(values, dtype=float)
    return v / np.linalg.norm(v)


def test_name_only_when_sure() -> None:
    assert judge(np.stack([_v(1, 0, 0.3)]), [8], NAMES, MATRIX)["име"] == А
    unsure = judge(np.stack([_v(1, 0.95, 0)]), [8], NAMES, MATRIX)  # двама са еднакво близо
    assert unsure["име"] is None and unsure["кандидат"] == А
    assert judge(np.stack([_v(0.2, 0, 1)]), [8], NAMES, MATRIX)["име"] is None  # непознат глас


def test_several_voices_in_one_turn() -> None:
    a, b = _v(1, 0, 0), _v(0, 1, 0)
    assert judge(np.stack([a, a, a, b, b]), [8] * 5, NAMES, MATRIX)["гласове"] == [А, Б]
    # На 1:05:40 от ВАдвС 26.11.2026 председателят се чува само в един откъс преди друг човек.
    assert judge(np.stack([a, a, a, b]), [8] * 4, NAMES, MATRIX)["гласове"] == [А, Б]
    assert judge(np.stack([a, a, a, b]), [8, 8, 8, 2], NAMES, MATRIX)["гласове"] == []  # твърде къс откъс


def test_speech_skips_music_and_is_taken_from_the_whole_turn() -> None:
    words = [Word(word="дума", start=i, end=i + 0.9) for i in (*range(10), *range(1000, 1400))]
    words.append(Word(word="...", start=500, end=560))
    spans = speech_of(words, Turn(speaker=А, start=0, end=1400, text=""))
    assert spans[0][0] == 0 and spans[-1][1] > 1380 and not any(400 < a < 900 for a, _ in spans)
    assert 45 <= sum(b - a for a, b in spans) <= 75


def test_only_confident_differences_are_offered() -> None:
    t = _transcript((А, 0, 5, "едно"), (Б, 5, 9, "две"), (А, 9, 12, "три"), (А, 12, 15, " "))
    results = [{"начало": s, "край": k, "име": n, "прилика": 0.7} for s, k, n in ((0, 5, А), (5, 9, А), (9, 12, None), (12, 15, Б))]
    assert [(c.начало, c.сега, c.предложено) for c in changes(t, results)] == [(5, Б, А)]
    t.turns[1].end = 7  # разделено след сравнението
    assert changes(t, results) == []


def test_statement_follows_its_turns() -> None:
    before = _transcript((А, 0, 5, "а"), (Б, 5, 9, "б"), (А, 9, 12, "в"), (А, 12, 15, "г"), (Б, 15, 20, "д"))
    протокол = _протокол(("00:00", А, "а"), ("00:05", В, "б"), ("00:09", А, "в г"), ("00:15", Б, "д"))

    def redo(*starts):
        after = rename_turns(before, [Избор(начало=s, сега=before.turns[i].speaker, предложено=В) for i, s in starts])
        result, changed, warnings = rename_statements(протокол, before, after)
        return [и.говорител for и in result.точки[0].изказвания], changed, warnings

    assert redo((2, 9), (3, 12)) == ([А, В, В, Б], 1, [])
    # Говорителят, сменен от секретаря в протокола, остава.
    assert redo((1, 5)) == ([А, В, А, Б], 0, [])
    names, changed, warnings = redo((3, 12))
    assert names == [А, В, А, Б] and changed == 0
    assert len(warnings) == 1 and "[00:12] говори Вера Стоева" in warnings[0]


def test_from_request_to_new_edit(env, monkeypatch, tmp_path) -> None:  # noqa: F811
    client, factory = env
    monkeypatch.setenv("SEKRETAR_VOICEPRINTS_DIR", str(tmp_path / "voices"))
    id = _upload(client)["id"]
    url = f"/meetings/{id}/speakers"
    assert client.post(f"{url}/identify").status_code == 409  # още няма протокол
    transcript = _transcript((А, 0, 5, "Добър ден."), (Б, 5, 9, "Здравейте."))
    with factory() as s:
        s.query(db.Job).delete()
        meeting = s.get(db.Meeting, id)
        jobs.save_transcript(s, meeting, transcript.model_dump())
        jobs.add_version(s, meeting, "чернова", _протокол(("00:00", А, "Добър ден."), ("00:05", Б, "Здравейте.")))
        s.commit()
    assert client.post(f"{url}/identify").status_code == 409  # няма проби
    save_library(tmp_path / "voices" / "sak.json", {В: [{"източник": "x", "секунди": 20, "отпечатък": [1.0]}]})
    assert client.get(f"{url}/changes").json() == {"ready": False, "changes": [], "without_voice": [А, Б]}
    assert client.post(f"{url}/identify").status_code == 202
    monkeypatch.setattr(jobs, "compare_apart", lambda *a: [
        {"начало": 0.0, "край": 5.0, "име": None, "прилика": 0.2}, {"начало": 5.0, "край": 9.0, "име": В, "прилика": 0.7}])
    assert jobs.run_once(factory, jobs.HANDLERS)
    found = client.get(f"{url}/changes").json()
    assert found["ready"] and [(c["сега"], c["предложено"]) for c in found["changes"]] == [(Б, В)]
    assert len(client.get(f"/meetings/{id}").json()["versions"]) == 1  # нищо не се сменя само

    choice = {"начало": 5.0, "сега": Б, "предложено": В}
    assert client.post(f"{url}/apply", json=[{**choice, "предложено": А}]).status_code == 409
    meeting = client.post(f"{url}/apply", json=[choice]).json()
    assert [v["kind"] for v in meeting["versions"]] == ["чернова", "редакция"]
    old, new = (client.get(f"/meetings/{id}/protocol?version={v}").json()["protocol"]["точки"][0]["изказвания"] for v in (1, 2))
    assert [и["говорител"] for и in old] == [А, Б] and [и["говорител"] for и in new] == [А, В]
    assert [и["резюме"] for и in new] == [и["резюме"] for и in old]
    assert [t["speaker"] for t in client.get(f"/meetings/{id}/transcript").json()["transcript"]["turns"]] == [А, В]
    assert client.get(f"{url}/changes").json()["changes"] == []
