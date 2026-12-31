"""Числата, чути в транскрипта — за сравнение с цифрите в протокола.

За разлика от :mod:`sekretar.numbers`, което избира едно тълкуване, тук се
събират всички разумни прочити. Номерата на дела се диктуват на части:
„двайсет и пет сто осемдесет и четири“ е 25184, „шейсет седем девет шест“ —
6796, а „десет осемдесет и седем“ може да е 1087 или 10087.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import islice

from sekretar.heard import heard_notes
from sekretar.numbers import _LEXICON
from sekretar.transcript import Transcript, Word

# Разговорни и сгрешени от разпознаването форми, които не са в речника за
# нормализация, и бройните форми за лица.
_EXTRA: dict[str, tuple[str, int]] = {
    "четри": ("unit", 4), "двата": ("unit", 2), "двете": ("unit", 2), "трите": ("unit", 3),
    "двама": ("unit", 2), "двамата": ("unit", 2), "трима": ("unit", 3), "тримата": ("unit", 3),
    "четирима": ("unit", 4), "петима": ("unit", 5), "шестима": ("unit", 6),
    "десетина": ("teen", 10), "двайсетина": ("ten", 20), "хиляда": ("thousand", 1000),
}
_WORDS = _LEXICON | _EXTRA
_KINDS = {"unit": 1, "teen": 2, "ten": 2, "hundred": 3}
# „седемдневен“, „шестмесечен“, „двугодишен“
_COMPOUND_RE = re.compile(r"^(\w+?)(?:дневн?|месечн?|годишн?|часов|членн?|стаен)\w*$")
_MAX_PARTS = 5


@dataclass
class Spoken:
    """Поредица от числови думи и прочитите ѝ (низове от цифри)."""

    start: float
    text: str
    readings: set[str] = field(default_factory=set)
    # Прочитите на всеки отрязък: повече от един значи, че е двусмислен.
    spans: list[set[str]] = field(default_factory=list)
    # Числова дума, дописана от KenLM („хи“ → „хиляди“).
    unsure: bool = False

    def alternatives(self, number: str) -> set[str] | None:
        """Другите прочити на отрязъка, чут като ``number``; None, ако не е чут."""
        found = [span - {number} for span in self.spans if number in span]
        return min(found, key=len) if found else None


@dataclass
class _Part:
    """Число под 1000 или множител („хиляди“)."""

    value: int
    start: int
    end: int
    scale: bool = False


def _clean(word: str) -> str:
    return re.sub(r"^\W+|\W+$", "", word).lower()


def is_number_word(word: str) -> bool:
    return _clean(word) in _WORDS


def _is_unsure(word: Word) -> bool:
    """Числова дума, дописана от KenLM по откъслек („хи“ → „хиляди“) или вмъкната без нищо чуто.

    „трийсетляди“ → „трийсет хиляди“ и „ше“ → „шест“ са само правопис.
    """
    core = _clean(word.word)
    return core in _WORDS and word.orig is not None and len(_clean(word.orig)) < len(core) / 2


def _runs(words: Iterable[Word]) -> list[tuple[int, int]]:
    """Отрязъците [от, до) с поредни числови думи; „и“ само между тях, край на изречение ги дели."""
    runs: list[tuple[int, int]] = []
    start = end = None
    for i, word in enumerate(words):
        core = _clean(word.word)
        if core in _WORDS or (start is not None and core == "стотин"):
            start, end = (i if start is None else start), i + 1
        elif start is not None and core != "и":
            runs.append((start, end))
            start = None
        if start is not None and word.word.rstrip("“\"»)").endswith((".", "?", "!")):
            runs.append((start, end))
            start = None
    if start is not None:
        runs.append((start, end))
    return runs


def mark_unsure(transcript: Transcript, glossary: list[str] | None = None) -> Transcript:
    """Копие за LLM-а, в което дописаните от KenLM числови думи не минават за чути.

    Отрязаните имена и съкращенията по букви получават бележка (:mod:`sekretar.heard`).

    Иначе „десет хи осемдесет и седем“ стига до него като сигурното 10087. Ако
    същото число е казано другаде без дописаната дума, тя се маха; иначе числото
    остава с „[неясно]“ след него — „хи“ понякога е бързо изречено „хиляди“.
    Поправените от секретаря думи нямат ``orig`` и остават както са.
    """
    words = transcript.words
    if [w.word for w in words] != [t for turn in transcript.turns for t in turn.text.split()]:
        return transcript  # думите не са подредени по изказванията
    runs = [words[a:b] for a, b in _runs(words)]
    clean = {tuple(_clean(w.word) for w in run) for run in runs if not any(map(_is_unsure, run))}
    notes = heard_notes(words, glossary)
    texts = [notes.get(i, w.word) for i, w in enumerate(words)]
    for a, b in _runs(words):
        unsure = [i for i in range(a, b) if _is_unsure(words[i])]
        if not unsure:
            continue
        heard = tuple(_clean(words[i].word) for i in range(a, b) if i not in unsure)
        if sum(core != "и" for core in heard) >= 2 and heard in clean:
            for i in unsure:
                texts[i] = ""
        else:
            texts[b - 1] += " [неясно]"
    result = iter(texts)
    turns = [
        turn.model_copy(update={"text": " ".join(filter(None, islice(result, len(turn.text.split()))))})
        for turn in transcript.turns
    ]
    return transcript.model_copy(update={"turns": turns})


def _parts(cores: list[str]) -> list[list[_Part]]:
    """Разделянията на поредицата; „осем сто“ е и 800, и 8 + 100."""
    variants: list[list[_Part]] = [[]]
    for joined in (True, False):
        parts: list[_Part] = []
        value, slot = 0, 4  # най-малкият вече запълнен разред: 3 стотици, 2 десетици, 1 единици
        open_group = False
        i = begin = end = 0
        while i < len(cores):
            core = cores[i]
            following = next((c for c in cores[i + 1 : i + 2]), "")
            kind, number = _WORDS.get(core, ("", 0))
            kind = kind.removeprefix("ord_")
            step = 1
            # „двайсет и пет сто“ е 25 и 100, не 20 и 500.
            hundreds = following == "стотин" or (following == "сто" and joined and not (open_group and slot == 2))
            if kind == "unit" and number >= 2 and hundreds:
                kind, number, step = "hundred", number * 100, 2
            at, i = i, i + step
            if kind in ("thousand", "scale"):
                if open_group:
                    parts.append(_Part(value, begin, end))
                elif kind == "thousand":
                    parts.append(_Part(1, at, i))
                parts.append(_Part(number, at, i, scale=True))
                value, slot, open_group = 0, 4, False
                continue
            rank = _KINDS.get(kind)
            if rank is None:  # „и“
                continue
            if open_group and rank < slot:
                value += number
            else:
                if open_group:
                    parts.append(_Part(value, begin, end))
                value, open_group, begin = number, True, at
            end = i
            slot = 1 if kind == "teen" else rank
        if open_group:
            parts.append(_Part(value, begin, end))
        if parts not in variants:
            variants.append(parts)
    return variants[1:]


def _readings(parts: list[_Part], result: dict[tuple[int, int], set[str]]) -> None:
    """Числата от последователни части — слепени, допълнени с нули или събрани — по отрязък думи."""
    for start, first in enumerate(parts):
        if first.scale:
            continue
        # (цифри, до колко може да се прибави следващата част)
        states = {(str(first.value), 0)}
        result.setdefault((first.start, first.end), set()).add(str(first.value))
        for part in parts[start + 1 : start + _MAX_PARTS]:
            new: set[tuple[str, int]] = set()
            for digits, room in states:
                if part.scale:
                    base, rest = (int(digits), 0) if not room else (int(digits) % room, int(digits) // room * room)
                    if base:
                        new.add((str(rest + base * part.value), part.value))
                elif room:
                    new.add((str(int(digits) + part.value), room))
                else:
                    new.add((digits + str(part.value), 0))
                    if part.value >= 10:  # „десет осемдесет и седем“ — и 10 087
                        new.add((digits + f"{part.value:03d}", 0))
            states = new
            result.setdefault((first.start, part.end), set()).update(digits for digits, _ in states)


def spoken_numbers(words: Iterable[Word]) -> list[Spoken]:
    """Поредиците от числови думи с часа и прочитите им."""
    words = list(words)
    result: list[Spoken] = []
    for start, end in _runs(words):
        run = words[start:end]
        spans: dict[tuple[int, int], set[str]] = {}
        for parts in _parts([_clean(w.word) for w in run]):
            _readings(parts, spans)
        result.append(Spoken(run[0].start, " ".join(w.word for w in run),
                             set().union(*spans.values()), list(spans.values()),
                             any(map(_is_unsure, run))))
    for word in words:
        core = _clean(word.word)
        compound = _COMPOUND_RE.match(core)
        if core.isdigit():
            reading = {core}
        elif compound and compound[1] in _WORDS:
            reading = {str(_WORDS[compound[1]][1])}
        else:
            continue
        result.append(Spoken(word.start, word.word, reading, [reading]))
    return sorted(result, key=lambda s: s.start)
