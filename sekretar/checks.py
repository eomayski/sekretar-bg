"""Автоматични проверки на черновата преди преглед от секретаря.

Проверките не поправят нищо — само връщат предупреждения, които редакторът
показва до съответното поле. Повторно пускане на LLM заради тях е скъпо
(локалният модел работи 10–20 минути), затова решението е на човека.
"""

from __future__ import annotations

import re

from sekretar.schema import Протокол
from sekretar.transcript import Transcript, format_timestamp

# Дума на латиница от поне три букви — признак за отклонение към друг език
# („работната groupe“). Термините от речника (UIA и т.н.) са разрешени.
_LATIN_RE = re.compile(r"\b[A-Za-z]{3,}\b")
# Дума, в която кирилица и латиница са смесени („Popита“, „недовeждане“) —
# такава дума е винаги грешка, дори с една латинска буква.
_WORD_RE = re.compile(r"\w+")
_HAS_LATIN = re.compile(r"[A-Za-z]")
_HAS_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def check_statements(
    протокол: Протокол,
    transcript: Transcript,
    speaker_names: dict[str, str] | None = None,
) -> list[str]:
    """Проверява, че всяко изказване сочи ред от транскрипта със същия говорител."""
    names = speaker_names or {}
    by_time: dict[str, set[str]] = {}
    for turn in transcript.turns:
        if turn.text.strip():
            by_time.setdefault(format_timestamp(turn.start), set()).add(
                names.get(turn.speaker, turn.speaker)
            )
    warnings: list[str] = []
    for точка in протокол.точки:
        for изказване in точка.изказвания:
            speakers = by_time.get(изказване.час.strip())
            if speakers is None:
                warnings.append(
                    f"Точка {точка.номер}: в транскрипта няма ред в [{изказване.час}] "
                    f"(изказване на {изказване.говорител})."
                )
            elif изказване.говорител not in speakers:
                warnings.append(
                    f"Точка {точка.номер}: в [{изказване.час}] говори "
                    f"{', '.join(sorted(speakers))}, а не {изказване.говорител}."
                )
    return warnings


def check_latin(протокол: Протокол, glossary: list[str] | None = None) -> list[str]:
    """Търси думи на латиница (освен термините от речника) и думи със смесени азбуки."""
    allowed = {w for term in glossary or [] for w in _LATIN_RE.findall(term)}
    warnings: list[str] = []

    def scan(where: str, text: str | None) -> None:
        if not text:
            return
        for word in _WORD_RE.findall(text):
            if not _HAS_LATIN.search(word):
                continue
            if _HAS_CYRILLIC.search(word):
                warnings.append(f"{where}: смесени кирилица и латиница „{word}“.")
            elif _LATIN_RE.fullmatch(word) and word not in allowed:
                warnings.append(f"{where}: дума на латиница „{word}“.")

    for точка in протокол.точки:
        prefix = f"Точка {точка.номер}"
        for field in ("заглавие", "обсъждане", "предложение", "решение", "отговорник", "срок"):
            scan(f"{prefix}, {field}", getattr(точка, field))
        for изказване in точка.изказвания:
            scan(f"{prefix}, изказване [{изказване.час}]", изказване.резюме)
    return warnings


def check_protocol(
    протокол: Протокол,
    transcript: Transcript,
    speaker_names: dict[str, str] | None = None,
    glossary: list[str] | None = None,
) -> list[str]:
    """Всички проверки заедно."""
    return check_statements(протокол, transcript, speaker_names) + check_latin(протокол, glossary)
