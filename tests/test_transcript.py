"""Тестове за четене и форматиране на транскрипт — без мрежа."""

from pathlib import Path

from sekretar.transcript import (
    Transcript,
    Turn,
    Word,
    format_timestamp,
    format_transcript,
    load_transcript,
)

FIXTURE = Path(__file__).parent / "fixtures" / "mock_meeting.json"


def test_format_timestamp_под_един_час() -> None:
    assert format_timestamp(0) == "00:00"
    assert format_timestamp(5.9) == "00:05"
    assert format_timestamp(65.4) == "01:05"
    assert format_timestamp(3599) == "59:59"


def test_format_timestamp_от_един_час_нататък() -> None:
    assert format_timestamp(3600) == "1:00:00"
    assert format_timestamp(3725) == "1:02:05"
    assert format_timestamp(7322.7) == "2:02:02"


def test_format_transcript_без_имена_ползва_суров_етикет() -> None:
    transcript = Transcript(
        turns=[
            Turn(speaker="SPEAKER_03", start=125.0, end=130.0, text="Здравейте."),
            Turn(speaker="SPEAKER_00", start=1.0, end=4.0, text="Други ред."),
        ]
    )
    result = format_transcript(transcript)
    assert result == "[02:05] SPEAKER_03: Здравейте.\n[00:01] SPEAKER_00: Други ред."


def test_format_transcript_с_имена_преброгва_етикетите() -> None:
    transcript = Transcript(
        turns=[
            Turn(speaker="SPEAKER_00", start=0.0, end=3.0, text="Откривам заседанието."),
            Turn(speaker="SPEAKER_04", start=65.4, end=70.0, text="Благодаря."),
        ]
    )
    result = format_transcript(
        transcript, {"SPEAKER_00": "Иван Петров", "SPEAKER_04": "Росица Георгиева"}
    )
    lines = result.splitlines()
    assert lines[0] == "[00:00] Иван Петров: Откривам заседанието."
    assert lines[1] == "[01:05] Росица Георгиева: Благодаря."


def test_format_transcript_пропуска_празни_изказвания() -> None:
    transcript = Transcript(
        turns=[
            Turn(speaker="SPEAKER_00", start=0.0, end=1.0, text=""),
            Turn(speaker="SPEAKER_01", start=2.0, end=3.0, text="   \n  "),
            Turn(speaker="SPEAKER_02", start=4.0, end=5.0, text="  Обсъждаме точката.  "),
        ]
    )
    result = format_transcript(transcript)
    assert result == "[00:04] SPEAKER_02: Обсъждаме точката."


def test_load_transcript_чета_фикстурата() -> None:
    transcript = load_transcript(FIXTURE)
    assert isinstance(transcript, Transcript)
    assert 20 <= len(transcript.turns) <= 30
    assert transcript.words == []
    assert transcript.text


def test_load_transcript_говорители_и_тайминги() -> None:
    transcript = load_transcript(FIXTURE)
    speakers = {turn.speaker for turn in transcript.turns}
    assert speakers == {"SPEAKER_00", "SPEAKER_01", "SPEAKER_02", "SPEAKER_03", "SPEAKER_04"}

    starts = [turn.start for turn in transcript.turns]
    assert starts == sorted(starts)

    for turn in transcript.turns:
        assert turn.text.strip()
        assert turn.end > turn.start


def test_transcript_моделите_игнорират_непознати_полета() -> None:
    transcript = Transcript.model_validate(
        {
            "text": "текст",
            "words": [{"word": "хубаво", "start": 0.0, "end": 0.5, "нещо": "странично"}],
            "turns": [{"speaker": "SPEAKER_00", "start": 0.0, "end": 1.0, "text": "и тук", "label": 3}],
            "extra_key": True,
        }
    )
    assert transcript.words[0].word == "хубаво"
    assert transcript.words[0].conf is None
    assert transcript.words[0].orig is None
    assert transcript.turns[0].text == "и тук"


def test_word_със_пълни_полета_и_orig() -> None:
    word = Word.model_validate({"word": "хиляди", "start": 1.0, "end": 1.4, "conf": 0.91, "orig": "хилядь"})
    assert word.conf == 0.91
    assert word.orig == "хилядь"