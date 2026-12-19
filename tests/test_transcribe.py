"""Тестове за помощните функции на transcribe.py — без модел и без мрежа."""

from sekretar.transcribe import shift_times


def test_shift_times_измества_думи_и_изказвания() -> None:
    result = {
        "words": [{"w": "Да", "start": 1.0, "end": 1.25}],
        "turns": [{"speaker": 0, "start": 1.0, "end": 2.5, "text": "Да."}],
    }
    shift_times(result, 600.0)
    assert result["words"][0]["start"] == 601.0
    assert result["words"][0]["end"] == 601.25
    assert result["turns"][0]["start"] == 601.0
    assert result["turns"][0]["end"] == 602.5


def test_shift_times_без_отместване_не_променя_нищо() -> None:
    result = {"words": [{"w": "Да", "start": 1.0, "end": 1.25}]}
    shift_times(result, 0.0)
    assert result["words"][0]["start"] == 1.0
