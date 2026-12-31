"""Точките на готов стенографски протокол, определени наново.

Моделът посочва само къде започва всяка точка. Изказванията, решенията, гласуванията и
редакциите на секретаря остават дума по дума — кодът ги премества под новите точки.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from sekretar.llm import LlmClient, LlmError
from sekretar.schema import Изказване, Протокол, Точка, номерирай_добавените
from sekretar.transcript import Transcript, Turn, format_timestamp, parse_timestamp
from sekretar.verbatim import НЕ_Е_ОБСЪЖДАНА, find_structure, split_turns, structure_parts, subpoint, without_quote


@dataclass
class _Абзац:
    """Част от изказване: в стенографската чернова всеки откъс от записа е отделен ред."""

    start: float
    text: str
    изказване: Изказване
    точка: Точка


@dataclass
class Начало:
    """От кой момент тече точката. ``номер`` до броя зададени точки е от дневния ред."""

    час: float
    номер: int
    решения_преди: bool = True  # гласуваното в същия откъс е по предишната точка


@dataclass
class Точки:
    начала: list[Начало]
    добавени: dict[int, str]
    основания: dict[int, str]
    подточки: list[tuple[float, str, int]] = field(default_factory=list)


def _words(text: str) -> Counter[str]:
    return Counter(re.findall(r"\w+", text.casefold()))


def _paragraphs(протокол: Протокол, transcript: Transcript) -> list[_Абзац]:
    """Всички редове по времето им в записа. Часът на ред вътре в изказване се търси по думите."""
    said = [(p.start, _words(p.text)) for p in split_turns(transcript).turns if re.search(r"\w", p.text)]
    timed: list[tuple[float, Точка, Изказване]] = []
    for точка in протокол.точки:
        previous = 0.0
        for и in точка.изказвания:
            at = parse_timestamp(и.час)
            previous = previous if at is None else at  # без час — след предишното
            timed.append((previous, точка, и))
    timed.sort(key=lambda x: x[0])
    result: list[_Абзац] = []
    for n, (at, точка, и) in enumerate(timed):
        end = next((t for t, _, _ in timed[n + 1:] if t > at), float("inf"))
        here = [(start, words) for start, words in said if at <= int(start) < end]
        lines = [line for line in и.резюме.split("\n") if line.strip()] or [""]
        position, start = 0, at
        for k, line in enumerate(lines):
            if k and len(lines) == len(here):
                start = here[k][0]
            elif k:
                words = _words(line)
                best = max(range(position, len(here)), default=None,
                           key=lambda j: (here[j][1] & words).total() / max(here[j][1].total(), words.total(), 1))
                if best is not None and (here[best][1] & words).total() * 2 >= words.total():
                    position, start = best, max(start, here[best][0])
            result.append(_Абзац(start, line, и, точка))
    return result


def find_points(client: LlmClient, протокол: Протокол, transcript: Transcript, agenda: list[str],
                glossary: list[str] | None = None,
                on_part: Callable[[int, int], None] | None = None) -> Точки:
    """Пита модела къде започва всяка точка. Чете текста на протокола, с поправките в него."""
    lines = _paragraphs(протокол, transcript)
    pieces = [Turn(speaker=a.изказване.говорител, start=a.start, end=a.start, text=a.text) for a in lines]
    texts = {i: a.text for i, a in enumerate(lines) if a.text}
    if not texts:
        raise ValueError("Протоколът няма изказвания.")
    total, step = len(structure_parts(texts)), 0

    def next_part() -> None:
        nonlocal step
        step += 1
        if on_part is not None:
            on_part(step, total)

    found = find_structure(client, pieces, texts, agenda, протокол.орган, протокол.дата, glossary, next_part)
    if found.lost:
        raise LlmError("Моделът не даде валиден отговор за всички части на записа. Протоколът не е променен.")
    if not found.starts:
        raise LlmError("Моделът не намери начало на нито една точка. Протоколът не е променен.")
    after = {(р.откъс, р.точка) for р in found.decisions}
    return Точки([Начало(pieces[i].start, n, решения_преди=(i, n) not in after) for i, n in sorted(found.starts.items())],
                 found.добавени, found.quotes, [(pieces[i].start, title, n) for i, title, n in found.подточки])


def move_to_points(протокол: Протокол, точки: Точки, transcript: Transcript, agenda: list[str]) -> tuple[Протокол, list[str]]:
    """Същият протокол с новите точки и предупрежденията за тях."""
    начала = sorted(точки.начала, key=lambda н: н.час)
    titles = {**dict(enumerate(agenda, start=1)), **точки.добавени}

    def open_at(at: float, vote: bool = False) -> int:
        point = 1 if agenda else начала[0].номер
        for н in начала:
            if at < int(н.час) or (vote and н.решения_преди and int(at) == int(н.час)):
                break
            point = н.номер
        return point

    new = {n: Точка(номер=n, заглавие=т, обсъждане="", основание=точки.основания.get(n) if n > len(agenda) else None)
           for n, т in titles.items()}
    moved: dict[int, Counter[int]] = {}  # стара точка → къде отидоха редовете ѝ
    first: dict[int, float] = {}
    last: tuple[Изказване, int] | None = None
    for a in _paragraphs(протокол, transcript):
        n = open_at(a.start)
        first.setdefault(n, a.start)
        moved.setdefault(a.точка.номер, Counter())[n] += len(a.text) + 1
        statements = new[n].изказвания
        if last is not None and last[0] is a.изказване and last[1] == n:
            statements[-1].резюме += "\n" + a.text
        else:
            начало = last is None or last[0] is not a.изказване
            statements.append(a.изказване.model_copy(update={
                "час": a.изказване.час if начало else format_timestamp(a.start), "резюме": a.text}))
        last = (a.изказване, n)

    for точка in протокол.точки:
        home = moved[точка.номер].most_common(1)[0][0] if точка.номер in moved else None
        for р in точка.решения:
            at = parse_timestamp(р.час) if р.час else None
            n = open_at(at, vote=True) if at is not None else home or open_at(0)
            new[n].решения.append(р.model_copy(deep=True))
        if точка.обсъждане.strip() and точка.обсъждане != НЕ_Е_ОБСЪЖДАНА:
            target = new[home or open_at(0)]
            target.обсъждане = "\n".join(filter(None, [target.обсъждане, точка.обсъждане]))
    for точка in new.values():
        точка.решения.sort(key=lambda р: (parse_timestamp(р.час) if р.час else None) or float("inf"))

    result = [new[n] for n in range(1, len(agenda) + 1)]
    result += sorted((new[n] for n in точки.добавени if n in first or new[n].решения),
                     key=lambda т: first.get(т.номер, float("inf")))
    opening = min(first, key=first.get) if first else None
    unquoted = [(new[n], at) for n, at in first.items()
                if n > len(agenda) and n != opening and not точки.основания.get(n)]
    номерирай_добавените(result, len(agenda))
    for точка in result:
        if not точка.изказвания and not точка.решения and not точка.обсъждане:
            точка.обсъждане = НЕ_Е_ОБСЪЖДАНА
    return (протокол.model_copy(update={"точки": result}),
            [without_quote(точка.номер, at) for точка, at in unquoted]
            + [subpoint(new[n].номер, at, title) for at, title, n in точки.подточки])
