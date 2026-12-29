"""Второ мнение за стенографския протокол: втори модел определя точките и решенията.

Моделът не знае кога греши, но два модела рядко грешат на едно и също място. Вторият
получава само транскрипта и дневния ред, без черновата, и отговорът му се сравнява с нея.
Текстът не се променя: всяка разлика отива в списъка за преглед с часа в записа. Място,
на което и двата модела грешат еднакво, остава неотбелязано.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from sekretar.llm import LlmClient
from sekretar.proofread import ЗаПреглед
from sekretar.schema import Протокол, Решение, Точка
from sekretar.transcript import Transcript, Turn, format_timestamp, parse_timestamp
from sekretar.verbatim import Structure, find_structure, raw_pieces, structure_parts

ВИД = "второ мнение"
# Началата са на откъси до ~75 секунди: съседен откъс не е различно мнение.
_POINT_SECONDS = 90.0
_VOTE_SECONDS = 120.0


def second_opinion(
    client: LlmClient, протокол: Протокол, transcript: Transcript, agenda: list[str],
    glossary: list[str] | None = None, on_part: Callable[[int, int], None] | None = None,
) -> list[ЗаПреглед]:
    """Разликите между протокола и отговора на втория модел, по реда в записа."""
    pieces, texts = raw_pieces(transcript)
    total, step = len(structure_parts(texts)), 0

    def next_part() -> None:
        nonlocal step
        step += 1
        if on_part is not None:
            on_part(step, total)

    found = find_structure(client, pieces, texts, agenda, протокол.орган, протокол.дата, glossary, next_part)
    return compare(протокол, found, pieces, list(texts), agenda)


def compare(протокол: Протокол, found: Structure, pieces: list[Turn], ids: list[int],
            agenda: list[str]) -> list[ЗаПреглед]:
    result: list[tuple[float, str, str | None]] = []
    lost = [(pieces[part[0]].start, pieces[part[-1]].end) for part in found.lost]
    for start, end in lost:
        result.append((start, f"До {format_timestamp(end)} няма второ мнение — вторият модел не даде валиден отговор.", None))

    def checked(at: float) -> bool:
        return not any(start <= at <= end + _POINT_SECONDS for start, end in lost)

    _points(протокол, found, pieces, ids, agenda, checked, result)
    _decisions(протокол, found, pieces, checked, result)
    if not result:
        return [ЗаПреглед(id="", вид=ВИД, преди="", прегледано=True,
                          причина="Вторият модел намери същите точки и решения.")]
    return [ЗаПреглед(id="", вид=ВИД, час=format_timestamp(at), преди="", след=text, причина=why)
            for at, why, text in sorted(result, key=lambda r: r[0])]


def _nearest(a: list[float], b: list[float], limit: float) -> dict[int, int]:
    """Двойки по най-малко разстояние, всяко място най-много веднъж."""
    pairs = sorted((abs(x - y), i, j) for i, x in enumerate(a) for j, y in enumerate(b) if abs(x - y) <= limit)
    result: dict[int, int] = {}
    for _, i, j in pairs:
        if i not in result and j not in result.values():
            result[i] = j
    return result


def _points(протокол: Протокол, found: Structure, pieces: list[Turn], ids: list[int], agenda: list[str],
            checked: Callable[[float], bool], result: list[tuple[float, str, str | None]]) -> None:
    timed = sorted(((at, n) for n, т in enumerate(протокол.точки) for и in т.изказвания
                    if (at := parse_timestamp(и.час)) is not None), key=lambda x: x[0])
    ours: list[tuple[float, Точка]] = []
    for (_, before), (at, n) in zip(timed, timed[1:]):
        if n != before:
            ours.append((at, протокол.точки[n]))
    open_at = found.open_at(ids, agenda)
    theirs = [(pieces[i].start, open_at[i]) for before, i in zip(ids, ids[1:]) if open_at[i] != open_at[before]]
    titles = {**dict(enumerate(agenda, start=1)), **found.добавени}

    pairs = _nearest([at for at, _ in ours], [at for at, _ in theirs], _POINT_SECONDS)
    for i, (at, точка) in enumerate(ours):
        if i not in pairs:
            if checked(at):
                result.append((at, f"Тук започва точка „{точка.заглавие}“, но вторият модел не намира нова точка — "
                                   "проверете дали не е част от предишната.", None))
            continue
        other = titles[theirs[pairs[i]][1]]
        if not точка.добавена and точка.заглавие in agenda and other in agenda and other != точка.заглавие:
            result.append((at, f"Тук започва точка „{точка.заглавие}“, а според втория модел — „{other}“.", None))
    for j, (at, n) in enumerate(theirs):
        if j not in pairs.values():
            result.append((at, f"Според втория модел тук започва точка „{titles[n]}“, а в протокола няма нова точка.", None))


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"\w+", text.casefold()) if len(w) > 3 or w.isdigit()}


def _inside(a: str, b: str) -> float:
    """Каква част от думите на ``a`` ги има в ``b``."""
    x, y = _stems(a), _stems(b)
    return len(x & y) / len(x) if x else 0.0


def _decisions(протокол: Протокол, found: Structure, pieces: list[Turn], checked: Callable[[float], bool],
               result: list[tuple[float, str, str | None]]) -> None:
    all_ours = [(parse_timestamp(р.час) if р.час else None, р) for т in протокол.точки for р in т.решения]
    ours: list[tuple[float, Решение]] = [(at, р) for at, р in all_ours if at is not None]
    untimed = [р for at, р in all_ours if at is None]
    theirs: list[tuple[float, Решение]] = [(pieces[р.откъс].start, р) for р in found.decisions]

    pairs: dict[int, int] = {}
    near = []
    for i, (x, a) in enumerate(ours):
        for j, (y, b) in enumerate(theirs):
            alike = max(_inside(a.текст, b.текст), _inside(b.текст, a.текст))
            if abs(x - y) <= _VOTE_SECONDS and alike >= 0.25:
                near.append((-round(alike, 1), abs(x - y), i, j))
    for _, _, i, j in sorted(near):
        if i not in pairs and j not in pairs.values():
            pairs[i] = j

    def part_of(at: float, р: Решение, others: list[tuple[float, Решение]]) -> bool:
        # Едното мнение дели „основен“ и „резервен“ на две решения, другото ги пише в едно.
        return any(abs(at - y) <= _VOTE_SECONDS and _inside(р.текст, b.текст) >= 0.7 for y, b in others)

    for i, (at, р) in enumerate(ours):
        if i in pairs:
            a, b = р.гласуване, theirs[pairs[i]][1].гласуване
            for name in ("за", "против", "въздържали"):
                x, y = (getattr(g, name) if g else None for g in (a, b))
                if x is not None and y is not None and x != y:
                    result.append((at, f"Гласували „{name}“: в протокола са {x}, а според втория модел — {y}.", None))
        elif checked(at) and not part_of(at, р, theirs):
            result.append((at, "Вторият модел не намира това решение — проверете дали е гласувано.", р.текст))
    for j, (at, р) in enumerate(theirs):
        if j in pairs.values() or part_of(at, р, ours) or any(_inside(р.текст, u.текст) >= 0.5 for u in untimed):
            continue
        result.append((at, "Вторият модел намира решение, което го няма в протокола.", р.текст))
