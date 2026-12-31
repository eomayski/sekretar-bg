"""Второ мнение за протокола: втори модел определя точките и решенията.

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
from sekretar.schema import СТЕНОГРАФСКИ, Протокол, Решение, Точка
from sekretar.transcript import Transcript, Turn, format_timestamp, parse_timestamp
from sekretar.verbatim import Structure, find_structure, raw_pieces, structure_parts

ВИД = "второ мнение"
# Началата са на откъси до ~75 секунди: съседен откъс не е различно мнение.
_POINT_SECONDS = 90.0
_VOTE_SECONDS = 120.0


# Кога може да е станало нещо: от — до, в секунди.
Span = tuple[float, float]


def second_opinion(
    client: LlmClient, протокол: Протокол | Callable[[], Протокол], transcript: Transcript, agenda: list[str],
    орган: str = "", дата: str = "", glossary: list[str] | None = None,
    on_part: Callable[[int, int], None] | None = None,
) -> list[ЗаПреглед]:
    """Разликите между протокола и отговора на втория модел, по реда в записа.

    Моделът отговаря дълго и през това време секретарят може да редактира — затова
    протоколът може да е функция, която го взема чак за сравнението.
    """
    pieces, texts = raw_pieces(transcript, glossary)
    total, step = len(structure_parts(texts)), 0

    def next_part() -> None:
        nonlocal step
        step += 1
        if on_part is not None:
            on_part(step, total)

    found = find_structure(client, pieces, texts, agenda, орган, дата, glossary, next_part)
    return compare(протокол() if callable(протокол) else протокол, found, pieces, list(texts), agenda,
                   [(t.start, t.end) for t in transcript.turns])


def compare(протокол: Протокол, found: Structure, pieces: list[Turn], ids: list[int],
            agenda: list[str], turns: list[Span] = ()) -> list[ЗаПреглед]:
    result: list[tuple[float, str, str | None]] = []
    lost = [(pieces[part[0]].start, pieces[part[-1]].end) for part in found.lost]
    for start, end in lost:
        result.append((start, f"До {format_timestamp(end)} няма второ мнение — вторият модел не даде валиден отговор.", None))

    def checked(at: float) -> bool:
        return not any(start <= at <= end + _POINT_SECONDS for start, end in lost)

    def until(at: float) -> float:
        # Резюмето пише часа на цялата реплика, а точката или гласуването може да са
        # минути по-късно в нея. В стенографския протокол часът е на самия откъс.
        if протокол.вид == СТЕНОГРАФСКИ:
            return at
        return max((end for start, end in turns if int(start) == int(at)), default=at)

    _points(протокол, found, pieces, ids, agenda, until, checked, result)
    _decisions(протокол, found, pieces, until, checked, result)
    if not result:
        return [ЗаПреглед(id="", вид=ВИД, преди="", прегледано=True,
                          причина="Вторият модел намери същите точки и решения.")]
    return [ЗаПреглед(id="", вид=ВИД, час=format_timestamp(at), преди="", след=text, причина=why)
            for at, why, text in sorted(result, key=lambda r: r[0])]


def _gap(span: Span, at: float) -> float:
    return max(span[0] - at, at - span[1], 0.0)


def _nearest(a: list[Span], b: list[float], limit: float) -> dict[int, int]:
    """Двойки по най-малко разстояние, всяко място най-много веднъж."""
    pairs = sorted((_gap(x, y), i, j) for i, x in enumerate(a) for j, y in enumerate(b) if _gap(x, y) <= limit)
    result: dict[int, int] = {}
    for _, i, j in pairs:
        if i not in result and j not in result.values():
            result[i] = j
    return result


def _points(протокол: Протокол, found: Structure, pieces: list[Turn], ids: list[int], agenda: list[str],
            until: Callable[[float], float], checked: Callable[[float], bool], result: list[tuple[float, str, str | None]]) -> None:
    timed = sorted(((at, n) for n, т in enumerate(протокол.точки) for и in т.изказвания
                    if (at := parse_timestamp(и.час)) is not None), key=lambda x: x[0])
    ours: list[tuple[float, Точка]] = []
    spans: list[Span] = []
    for (_, before), (at, n) in zip(timed, timed[1:]):
        if n != before:
            ours.append((at, протокол.точки[n]))
            spans.append((at, until(at)))
    open_at = found.open_at(ids, agenda)
    theirs = [(pieces[i].start, open_at[i]) for before, i in zip(ids, ids[1:]) if open_at[i] != open_at[before]]
    titles = {**dict(enumerate(agenda, start=1)), **found.добавени}

    pairs = _nearest(spans, [at for at, _ in theirs], _POINT_SECONDS)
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


def _decisions(протокол: Протокол, found: Structure, pieces: list[Turn],
               until: Callable[[float], float], checked: Callable[[float], bool],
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
            gap = _gap((x, until(x)), y)
            if gap <= _VOTE_SECONDS and alike >= 0.25:
                near.append((-round(alike, 1), gap, i, j))
    for _, _, i, j in sorted(near):
        if i not in pairs and j not in pairs.values():
            pairs[i] = j

    def part_of(р: Решение, other: Решение, gap: float) -> bool:
        # Едното мнение дели „основен“ и „резервен“ на две решения, другото ги пише в едно.
        return gap <= _VOTE_SECONDS and _inside(р.текст, other.текст) >= 0.7

    for i, (at, р) in enumerate(ours):
        if i in pairs:
            a, b = р.гласуване, theirs[pairs[i]][1].гласуване
            for name in ("за", "против", "въздържали"):
                x, y = (getattr(g, name) if g else None for g in (a, b))
                if x is not None and y is not None and x != y:
                    result.append((at, f"Гласували „{name}“: в протокола са {x}, а според втория модел — {y}.", None))
        elif checked(at) and not any(part_of(р, b, _gap((at, until(at)), y)) for y, b in theirs):
            result.append((at, "Вторият модел не намира това решение — проверете дали е гласувано.", р.текст))
    for j, (at, р) in enumerate(theirs):
        if j in pairs.values() or any(part_of(р, a, _gap((x, until(x)), at)) for x, a in ours) or any(_inside(р.текст, u.текст) >= 0.5 for u in untimed):
            continue
        result.append((at, "Вторият модел намира решение, което го няма в протокола.", р.текст))
