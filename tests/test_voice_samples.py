"""Гласови проби: откъси, съмнения, предположения по разговора и API."""

import json

import numpy as np
import pytest
from test_api import _upload, env  # noqa: F401 — env е fixture

from sekretar import db, speaker_hints, voice_samples
from sekretar.transcript import Transcript


def _turn(speaker, start, text, pace=0.4):
    words = [{"word": w, "start": start + i * pace, "end": start + i * pace + 0.3, "conf": 0.9}
             for i, w in enumerate(text.split())]
    return {"speaker": speaker, "start": start, "end": words[-1]["end"], "text": text}, words


def _transcript(*turns):
    built = [_turn(*t) for t in turns]
    return Transcript.model_validate({"turns": [t for t, _ in built], "words": [w for _, ws in built for w in ws]})


def _voice(*parts):
    v = np.zeros(4)
    for i, x in enumerate(parts):
        v[i] = x
    return v / np.linalg.norm(v)


NAMES = ["Иван Петров", "Красимира Иванова", "Катя Иванова", "Емил Ядков"]


# --- Предположения ---


def test_поканата_и_благодарността_сочат_говорителя() -> None:
    t = _transcript((0, 0, "Нека да чуем. Заповядайте, колега Петров."), (1, 10, "Имам едно предложение по точката."),
                    (0, 20, "Благодаря на колегата Петров. Други?"))
    hint = speaker_hints.suggest(t, NAMES)
    assert set(hint) == {"SPEAKER_01"}
    assert hint["SPEAKER_01"].име == "Иван Петров" and len(hint["SPEAKER_01"].цитати) == 2


@pytest.mark.parametrize("text", [
    "Да, благодаря, колега Петров.",
    "Заповядайте, а след това колегата Петров.",
    "Това е въпрос на колегата Петров.",
    "Заповядайте, колега Иванова.",  # двама с тази фамилия
    "Колегата Петров вече е подал своето становище и ние го приехме единодушно миналия път.",
])
def test_споменаването_не_е_покана(text) -> None:
    assert speaker_hints.suggest(_transcript((0, 0, text), (1, 20, "Добре.")), NAMES) == {}


def test_обща_фамилия_с_малко_име_и_думата_на() -> None:
    t = _transcript((0, 0, "Заповядайте, колега Красимира Иванова."), (1, 10, "Добре."),
                    (0, 20, "Давам думата на колегата Ядков."), (2, 30, "Да."))
    assert {s: h.име for s, h in speaker_hints.suggest(t, NAMES).items()} == {
        "SPEAKER_01": "Красимира Иванова", "SPEAKER_02": "Емил Ядков"}


def test_противоречиви_места_не_дават_предположение() -> None:
    t = _transcript((0, 0, "Заповядайте, колега Петров."), (1, 10, "Да."),
                    (0, 20, "Заповядайте, колега Ядков."), (1, 30, "Да."))
    assert speaker_hints.suggest(t, NAMES) == {}


# --- Откъси ---


def test_откъсите_са_непрекъсната_реч_без_застъпване() -> None:
    long = " ".join(["дума"] * 50)
    t = _transcript((0, 0, long), (1, 100, long), (2, 105, "да да да"), (0, 200, " ".join(["..."] * 40)), (0, 300, "ало", 5))
    found = voice_samples.pieces_by_speaker(t)
    pieces = found["SPEAKER_00"][1]
    assert [round(p.начало) for p in pieces] == [0, 12]  # на части; точките и кратката реплика отпадат
    assert all(p.край - p.начало <= 12 for p in pieces)
    assert all(p.край <= 105 or p.начало >= 106 for p in found["SPEAKER_01"][1])
    assert found["SPEAKER_02"][1] == []


def test_речта_се_отделя_от_тишината() -> None:
    rng = np.random.default_rng(0)
    silence, speech = rng.normal(0, 1e-4, 32000), rng.normal(0, 0.1, 64000)
    spans = voice_samples.speech_in(np.concatenate([silence, speech, silence]))
    assert len(spans) == 1 and spans[0] == pytest.approx((2, 6), abs=0.1)
    assert voice_samples.speech_in(np.zeros(32000)) == []


# --- Съмнения ---


def test_съмненията() -> None:
    a, b = _voice(1), _voice(0, 1)
    library = {"Иван Петров": [{"отпечатък": a.tolist(), "секунди": 10}], "Емил Ядков": [{"отпечатък": b.tolist()}]}
    check = lambda windows, name: voice_samples.doubts(np.array(windows), [8.0] * len(windows), name, library)  # noqa: E731
    assert check([a, a], "Иван Петров") == []
    assert check([_voice(0, 0, 1)], "Нов Човек") == []
    assert "повече от един" in check([a, a, b], "Иван Петров")[0]
    assert [("не прилича" in d, "Ядков" in d) for d in check([b], "Иван Петров")] == [(True, False), (False, True)]


# --- API ---


@pytest.fixture
def voices(env, tmp_path, monkeypatch):  # noqa: F811
    client, factory = env
    monkeypatch.setenv("SEKRETAR_VOICEPRINTS_DIR", str(tmp_path / "гласове"))
    state = {"vector": _voice(1), "seconds": 16.0, "calls": []}

    def fake(path, spans):
        assert path.exists()
        state["calls"].append((path, spans))
        if state["seconds"] < 8:
            return {"секунди": state["seconds"], "тежести": [], "отпечатъци": []}
        return {"секунди": state["seconds"], "тежести": [8.0, 8.0], "отпечатъци": [state["vector"].tolist()] * 2}

    monkeypatch.setattr(voice_samples, "_windows_apart", fake)
    return client, factory, state, tmp_path / "гласове" / "sak.json"


def _add(client, name, **data):
    return client.post("/organizations/sak/voices", data={"name": name, "source": "микрофон", **data},
                       files={"recording": ("запис.webm", b"x")})


def test_проба_от_файл_и_изтриване(voices) -> None:
    client, _, state, library = voices
    response = _add(client, " Иван  Петров ")
    assert response.status_code == 201, response.text
    assert response.json()[0]["name"] == "Иван Петров" and response.json()[0]["samples"][0]["source"] == "микрофон"
    assert "отпечатък" not in response.text
    assert not state["calls"][0][0].exists()  # качената проба не се пази
    assert client.get("/organizations").json()[0]["voiceprints"] == ["Иван Петров"]
    sample = response.json()[0]["samples"][0]["id"]
    assert client.delete(f"/organizations/sak/voices/{sample}").json() == []
    assert client.delete(f"/organizations/sak/voices/{sample}").status_code == 404
    assert json.loads(library.read_text(encoding="utf-8")) == {}


def test_съмнителна_проба_се_записва_само_с_потвърждение(voices) -> None:
    client, _, _, library = voices
    _add(client, "Иван Петров")
    refused = _add(client, "Емил Ядков")
    assert refused.status_code == 409 and "Иван Петров" in refused.json()["detail"]
    assert list(json.loads(library.read_text(encoding="utf-8"))) == ["Иван Петров"]
    assert _add(client, "Емил Ядков", force="true").status_code == 201


def test_малко_реч_без_име_и_повредена_библиотека(voices) -> None:
    client, _, state, library = voices
    assert _add(client, "  ").status_code == 422
    state["seconds"] = 3.0
    assert "3 s" in _add(client, "Иван Петров").json()["detail"]
    state["seconds"] = 16.0
    library.parent.mkdir(exist_ok=True)
    library.write_text("{", encoding="utf-8")
    assert _add(client, "Иван Петров").status_code == 422
    assert library.read_text(encoding="utf-8") == "{"  # не се презаписва


def test_проба_от_заседание(voices) -> None:
    client, factory, state, _ = voices
    meeting = _upload(client)["id"]
    url = "/organizations/sak/voices/from-meeting"
    body = {"name": "Иван Петров", "meeting_id": meeting, "spans": [[20, 28], [5, 13]]}
    response = client.post(url, json=body)
    assert response.status_code == 201, response.text
    assert state["calls"][0][1] == [(5, 13), (20, 28)]
    assert "00:05, 00:20" in response.json()[0]["samples"][0]["source"]
    assert client.post(url, json={**body, "spans": []}).status_code == 422
    assert client.post(url, json={**body, "spans": [[9, 3]]}).status_code == 422
    client.post("/organizations", json={"slug": "drug", "name": "Друг"})
    assert client.post("/organizations/drug/voices/from-meeting", json=body).status_code == 422


def test_говорителите_с_предположение(voices) -> None:
    client, factory, _, _ = voices
    meeting = _upload(client)["id"]
    t = _transcript((0, 0, "Заповядайте, колега Ядков."), (1, 10, " ".join(["дума"] * 20)), ("Иван Петров", 30, "Да."))
    with factory() as session:
        row = session.get(db.Meeting, meeting)
        row.organization.members = NAMES
        if row.transcript:
            row.transcript.data = t.model_dump(mode="json")
        else:
            row.transcript = db.Transcript(data=t.model_dump(mode="json"), identification=[])
        session.commit()
    speakers = {s["speaker"]: s for s in client.get(f"/meetings/{meeting}/speakers").json()}
    assert speakers["SPEAKER_01"]["suggestion"]["name"] == "Емил Ядков"
    assert speakers["SPEAKER_01"]["suggestion"]["votes"] == 1 and len(speakers["SPEAKER_01"]["pieces"]) == 1
    assert speakers["Иван Петров"]["suggestion"] is None


def test_следи_за_присъствието(voices) -> None:
    client, factory, _, _ = voices
    meeting = _upload(client)["id"]
    t = _transcript(("Гост Гостев", 0, "Присъства колегата Петров."), (1, 10, "Да."))
    with factory() as session:
        row = session.get(db.Meeting, meeting)
        row.organization.members = ["Иван Петров", "Асен Ядков"]
        row.transcript.data = t.model_dump(mode="json")
        session.commit()
    rows = client.get(f"/meetings/{meeting}/attendance").json()
    assert [(r["name"], r["member"], r["statements"], len(r["present"])) for r in rows] == [
        ("Иван Петров", True, 0, 1), ("Асен Ядков", True, 0, 0), ("Гост Гостев", False, 1, 0)]
