"""Предложението за присъствието идва само от казаното в записа."""

from sekretar.attendance import traces
from sekretar.transcript import Transcript, Turn

NAMES = ["Асен Георгиев", "Нина Седефова", "Красимира Иванова", "Катя Иванова", "Златимир Жечев", "Галин Попов"]


def _of(*turns: tuple[str, str]) -> dict:
    t = Transcript(text="", words=[], turns=[
        Turn(speaker=s, start=i * 10, end=i * 10 + 9, text=x) for i, (s, x) in enumerate(turns)])
    return {s.име: s for s in traces(t, NAMES)}


def test_изброените_и_говорилите() -> None:
    found = _of(
        ("SPEAKER_00", "На заседанието присъстват в залата на съвета. колегите Асен Георгиев, Дина Седефова и Катя Иванова. "
                       "Само тях виждам. Галин Попов ще докладва."),
        ("Красимира Иванова", "Благодаря."),
    )
    assert [n for n, s in found.items() if s.присъства] == ["Асен Георгиев", "Нина Седефова", "Катя Иванова"]
    assert "Дина Седефова" in found["Нина Седефова"].присъства[0].текст  # цитатът е това, което е чуто
    assert (found["Красимира Иванова"].изказвания, found["Красимира Иванова"].говори_от) == (1, 10)
    assert not found["Галин Попов"].присъства and not found["Галин Попов"].отсъства


def test_отсъстващите() -> None:
    found = _of(
        ("SPEAKER_00", "Тук е съставът, като отсъства колегата Жечев. Асен Георгиев не се е включил."),
        ("SPEAKER_00", "Попов може да присъства на другото. Седефова не присъства."),
    )
    assert [n for n, s in found.items() if s.отсъства] == ["Асен Георгиев", "Златимир Жечев"]
    assert not any(s.присъства for s in found.values())


def test_обща_фамилия_не_сочи_никого() -> None:
    assert not any(s.присъства for s in _of(("SPEAKER_00", "Присъства колегата Иванова.")).values())
