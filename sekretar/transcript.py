"""Модели и помощни функции върху изхода на bgmasr.

Ключовете съответстват на това, което bgmasr връща (``text``, ``words``,
``turns``), затова имената на полетата са на английски.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


class Word(BaseModel):
    """Една разпозната дума с тайминг.

    bgmasr записва думата под ключ ``w``; приема се и ``word``.
    ``orig`` се появява само при думи, коригирани от KenLM езиковия модел.
    """

    model_config = ConfigDict(extra="ignore")

    word: str = Field(validation_alias=AliasChoices("word", "w"))
    start: float
    end: float
    conf: float | None = None
    orig: str | None = None


def speaker_label(speaker: int | str) -> str:
    """Превръща номера на говорител от bgmasr (0, 1, …) в етикет ``SPEAKER_00``."""
    if isinstance(speaker, int):
        return f"SPEAKER_{speaker:02d}"
    return speaker


class Turn(BaseModel):
    """Един последователен изказване на един говорител.

    bgmasr номерира говорителите с числа; те се превръщат в етикети
    ``SPEAKER_00``, ``SPEAKER_01`` и т.н.
    """

    model_config = ConfigDict(extra="ignore")

    speaker: str
    start: float
    end: float
    text: str

    @field_validator("speaker", mode="before")
    @classmethod
    def _етикет(cls, value: object) -> object:
        if isinstance(value, int) and not isinstance(value, bool):
            return speaker_label(value)
        return value


class Transcript(BaseModel):
    """Цял транскрипт от едно заседание."""

    model_config = ConfigDict(extra="ignore")

    text: str = ""
    words: list[Word] = Field(default_factory=list)
    turns: list[Turn]
    # Чутото от втория модел за реч (second_listener) — само за проверките, не е част от транскрипта.
    second: list[Word] = Field(default_factory=list, exclude=True)


def load_transcript(path: str | Path) -> Transcript:
    """Зарежда транскрипт от UTF-8 JSON файл."""
    with open(path, encoding="utf-8") as file:
        data = json.load(file)
    return Transcript.model_validate(data)


def format_timestamp(seconds: float) -> str:
    """Форматира секунди като ``MM:SS`` или ``H:MM:SS`` след един час."""
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def parse_timestamp(час: str) -> float | None:
    """„MM:SS“ или „H:MM:SS“ -> секунди; ``None`` при друг формат."""
    try:
        parts = [int(p) for p in час.strip().split(":")]
    except ValueError:
        return None
    if len(parts) not in (2, 3):
        return None
    return float(sum(p * 60**i for i, p in enumerate(reversed(parts))))


def format_transcript(
    transcript: Transcript, speaker_names: dict[str, str] | None = None
) -> str:
    """Връща транскрипта като текст с един ред на изказване.

    Всеки ред е ``[<час:минути>] <име>: <текст>``. Името се взема от
    ``speaker_names``, ако за дадения етикет има име; иначе се ползва суровият
    етикет (например ``SPEAKER_03``). Изказванията с празен текст се пропускат.
    """
    names = speaker_names or {}
    lines: list[str] = []
    for turn in transcript.turns:
        text = turn.text.strip()
        if not text:
            continue
        name = names.get(turn.speaker, turn.speaker)
        lines.append(f"[{format_timestamp(turn.start)}] {name}: {text}")
    return "\n".join(lines)


def format_srt_timestamp(seconds: float) -> str:
    """Форматира секунди като SRT време ``HH:MM:SS,mmm``."""
    if seconds < 0:
        seconds = 0
    total_ms = round(seconds * 1000)
    hours, remainder = divmod(total_ms, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def to_srt(
    transcript: Transcript, speaker_names: dict[str, str] | None = None
) -> str:
    """Връща транскрипта във формат SRT, по един субтитър на изказване."""
    names = speaker_names or {}
    cues: list[str] = []
    number = 0
    for turn in transcript.turns:
        text = turn.text.strip()
        if not text:
            continue
        number += 1
        name = names.get(turn.speaker, turn.speaker)
        start = format_srt_timestamp(turn.start)
        end = format_srt_timestamp(turn.end)
        cues.append(f"{number}\n{start} --> {end}\n{name}: {text}")
    if not cues:
        return ""
    return "\n\n".join(cues) + "\n"