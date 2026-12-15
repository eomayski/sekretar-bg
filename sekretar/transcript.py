"""Модели и помощни функции върху изхода на bgmasr.

Ключовете съответстват на това, което bgmasr връща (``text``, ``words``,
``turns``), затова имената на полетата са на английски.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class Word(BaseModel):
    """Една разпозната дума с тайминг.

    ``orig`` се появява само при думи, коригирани от KenLM езиковия модел.
    """

    model_config = ConfigDict(extra="ignore")

    word: str
    start: float
    end: float
    conf: float | None = None
    orig: str | None = None


class Turn(BaseModel):
    """Един последователен изказване на един говорител."""

    model_config = ConfigDict(extra="ignore")

    speaker: str
    start: float
    end: float
    text: str


class Transcript(BaseModel):
    """Цял транскрипт от едно заседание."""

    model_config = ConfigDict(extra="ignore")

    text: str = ""
    words: list[Word] = Field(default_factory=list)
    turns: list[Turn]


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