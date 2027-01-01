"""Вторият модел за реч: настройката, стъпката преди черновата и проверките с него."""

import pytest
from test_checks import _protocol

from sekretar import db, jobs, second_listener, settings
from sekretar.checks import check_audio, check_numbers
from sekretar.transcript import Transcript, Turn, Word

BODY = {"base_url": "http://127.0.0.1:8888/v1", "draft_model": "qwen", "proofread_model": "gemma",
        "proofread": False, "asr_device": "cpu"}


def _words(text: str, start: float = 10.0, conf: float | None = None) -> list[Word]:
    return [Word(word=w, start=start + i * 0.4, end=start + i * 0.4 + 0.3, conf=conf) for i, w in enumerate(text.split())]


def _transcript(first: list[Word], second: str = "", at: float = 10.0) -> Transcript:
    transcript = Transcript(words=first, turns=[Turn(speaker="А", start=5, end=60, text="")])
    transcript.second = _words(second, at)
    return transcript


ДЕЛО = _protocol([{"час": "00:05", "говорител": "А", "резюме": "Решение № 1125 от заседанието."}], обсъждане="")


def test_число_чуто_различно_се_показва_с_двата_прочита() -> None:
    first = _words("решение номер хиляда сто двайсет и пет")
    assert check_numbers(ДЕЛО, _transcript(first)) == []
    found = check_numbers(ДЕЛО, _transcript(first, "решение номер две хиляди сто двадесет и пет"))
    assert found == [
        "Точка 1, изказване [00:05]: числото „1125“, около [00:10] „Решение № 1125 от заседанието.“, "
        "вторият модел за реч го чува като „две хиляди сто двадесет и пет“. Преслушайте го."
    ]


@pytest.mark.parametrize("second", ["номер 2125.", "номер 21-25 от", "номер 2 125 от", "номер 2125/2022 г."])
def test_число_с_цифри_и_на_части(second) -> None:
    (found,) = check_numbers(ДЕЛО, _transcript(_words("номер хиляда сто двайсет и пет"), second))
    assert "вторият модел за реч го чува като „2" in found


@pytest.mark.parametrize("second", [
    "номер 1125.", "номер 11-25 от", "номер 1 1 25,", "номер 25 от",
    "решение номер хиляда сто двадесет и пет",  # същото число с други думи
    "решение номер от заседанието",  # не е чул число — само шум
    "",  # не е пускан
])
def test_потвърдено_или_нечуто_число_не_се_показва(second) -> None:
    assert check_numbers(ДЕЛО, _transcript(_words("решение номер хиляда сто двайсет и пет"), second)) == []


def test_съседно_число_не_е_друг_прочит() -> None:
    assert check_numbers(ДЕЛО, _transcript(_words("номер хиляда сто двайсет и пет"), "номер сто и пет")) == []  # изпусната част
    first = _words("номер хиляда сто двайсет и пет") + _words("от две хиляди двайсет и трета", 14.0)
    transcript = _transcript(first, "от две хиляди двадесет и трета", 14.0)
    assert check_numbers(ДЕЛО, transcript) == []


def test_потвърдените_несигурни_думи_не_се_показват() -> None:
    протокол = _protocol([{"час": "00:05", "говорител": "А", "резюме": "Говори."}])
    first = _words("наредбата отпада", conf=0.3)
    assert "2 несигурно" in check_audio(протокол, _transcript(first))[0]
    one = check_audio(протокол, _transcript(first, "наредбата остава"))[0]
    assert "1 несигурно" in one and "отпада" in one and "наредбата" not in one
    assert check_audio(протокол, _transcript(first, "наредбата отпада")) == []
    # Същата дума, казана по друго време, не е потвърждение.
    assert "2 несигурно" in check_audio(протокол, _transcript(first, "наредбата отпада", 30.0))[0]


@pytest.fixture
def meeting():
    engine = db.make_engine("sqlite:///:memory:")
    session = db.make_session_factory(engine)()
    organization = db.Organization(slug="o", name="О", glossary="")
    meeting = db.Meeting(organization=organization, date="2026-01-01", recording_path="x.mp4", agenda=[])
    session.add(meeting)
    jobs.save_transcript(session, meeting, {"words": [], "turns": []})
    yield session, meeting
    session.close()


def test_чува_се_веднъж(meeting, monkeypatch) -> None:
    session, m = meeting
    calls: list[str] = []

    def listen(path, on_percent=None, model=None):
        calls.append(path)
        return [{"word": "кисьова", "start": 1.0, "end": 1.5}]

    monkeypatch.setattr(second_listener, "listen", listen)
    assert jobs._listen_again(session, m) == [] and jobs._listen_again(session, m) == []
    assert calls == ["x.mp4"]
    transcript = jobs.transcript_of(m)
    assert transcript.second[0].word == "кисьова"
    assert "second" not in transcript.model_dump()  # не отива в плейъра и в редакциите на транскрипта
    jobs.save_transcript(session, m, {"words": [], "turns": []})
    assert m.transcript.second is None  # нов транскрипт — ново сравнение


def test_грешка_не_спира_черновата(meeting, monkeypatch) -> None:
    session, m = meeting
    monkeypatch.setenv("SEKRETAR_SECOND_ASR_DIR", "няма-такава")
    (warning,) = jobs._listen_again(session, m)
    assert "не е сравнено" in warning and m.transcript.second is None


def test_настройката_иска_изтеглен_модел(monkeypatch) -> None:
    monkeypatch.setenv("SEKRETAR_SECOND_ASR_DIR", "няма-такава")
    assert settings.save(**BODY).second_listener is False
    with pytest.raises(ValueError, match="bgmasr-tiny"):
        settings.save(**BODY, second_listener=True)
    monkeypatch.setattr(settings, "available", lambda: True)
    assert settings.save(**BODY, second_listener=True).second_listener is True
    assert settings.save(**BODY).second_listener is True  # без промяна
    assert settings.save(**BODY, second_listener=False).second_listener is False
