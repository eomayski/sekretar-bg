"""Предложение за присъствието — по самия запис.

Следите са две: човекът говори в записа, или председателят го изброява
(„присъстват колегите …“, „отсъства колегата …“). Това е само предложение с
цитати: присъствието има правна стойност и го потвърждава секретарят. За когото
няма следа, не се предлага нищо — мълчанието не значи, че го е нямало.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from sekretar.transcript import Transcript

_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
_SENTENCE = re.compile(r"[^.!?]+")
# „може да присъства“ и „който присъстваше“ не са проверка на кворума.
_PRESENT = re.compile(r"(?<!да )(?<!не )\bприсъстват?\b", re.IGNORECASE)
_ABSENT_BEFORE = re.compile(r"(?<!да )(?<!не )\bотсъстват?\b|\bняма (?:го|я|ги)\b", re.IGNORECASE)
_ABSENT_AFTER = re.compile(r"\bне се (?:е|са) включил[аи]?\b", re.IGNORECASE)
_LOOK_AHEAD = 3
_SIMILAR_FIRST = 0.6
_SIMILAR_LAST = 0.85


@dataclass
class Споменаване:
    секунда: float
    текст: str


@dataclass
class Следи:
    име: str
    изказвания: int = 0
    говори_от: float | None = None
    присъства: list[Споменаване] = field(default_factory=list)
    отсъства: list[Споменаване] = field(default_factory=list)


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _named(text: str, names: list[str]) -> list[tuple[int, str]]:
    """(място, име) на изброените хора.

    Едното от двете имена трябва да е чуто точно, а другото може да е
    сбъркано от разпознаването („Дина Седефова“). Само фамилия стига, когато е
    на един човек и пред нея няма друго собствено име.
    """
    tokens = [(m.start(), m.group()) for m in _TOKEN.finditer(text)]
    people = [(n, parts) for n in names if len(parts := [p.lower() for p in _TOKEN.findall(n)]) >= 2]
    surnames = Counter(parts[-1] for _, parts in people)
    found: list[tuple[int, str]] = []
    for i, (at, token) in enumerate(tokens):
        if not token[0].isupper():
            continue
        last = token.lower()
        first = tokens[i - 1][1] if i and tokens[i - 1][1][0].isupper() else None
        # Между двете имена няма запетая или друг знак.
        if first and text[tokens[i - 1][0] + len(first):at].strip():
            first = None
        if first and first.lower() in ("колега", "колегата", "колегите", "адвокат"):
            first = None
        scored: list[tuple[float, str]] = []
        for name, parts in people:
            same = last == parts[-1]
            if first is None:
                if same and surnames[last] == 1:
                    scored.append((1.0, name))
                continue
            f = _similar(first.lower(), parts[0])
            if same and (f == 1 or (surnames[last] == 1 and f >= _SIMILAR_FIRST)):
                scored.append((1 + f, name))
            elif f == 1 and (close := _similar(last, parts[-1])) >= _SIMILAR_LAST:
                scored.append((1 + close, name))
        if scored:
            found.append((at, max(scored)[1]))
    return found


def _around(text: str, at: int) -> str:
    """Няколко думи около името."""
    start, end = max(0, at - 60), min(len(text), at + 60)
    words = text[start:end].split()
    if start:
        words[0] = "…"
    if end < len(text):
        words[-1] = "…"
    return " ".join(words)


def _time(transcript: Transcript, start: float, end: float, text: str, at: int) -> float:
    """Приблизителното време на място в изказването — по поредната дума в него."""
    words = [w for w in transcript.words if start <= w.start <= end and _TOKEN.search(w.word)]
    k = len([w for w in text[:at].split() if _TOKEN.search(w)])
    return words[min(k, len(words) - 1)].start if words else start


def traces(transcript: Transcript, names: list[str]) -> list[Следи]:
    """Следите за всяко от имената, в същия ред."""
    result = {n: Следи(n) for n in dict.fromkeys(names)}
    for turn in transcript.turns:
        if (own := result.get(turn.speaker)) and turn.text.strip():
            own.изказвания += 1
            if own.говори_от is None:
                own.говори_от = turn.start

        def add(kind: str, name: str, at: int) -> None:
            mentions: list[Споменаване] = getattr(result[name], kind)
            mentions.append(Споменаване(_time(transcript, turn.start, turn.end, turn.text, at), _around(turn.text, at)))

        listing = 0  # още колко изречения може да продължи изброяването
        for m in _SENTENCE.finditer(turn.text):
            sentence, base = m.group(), m.start()
            found = _named(sentence, list(result))
            if cue := _ABSENT_BEFORE.search(sentence):
                for at, name in found:
                    if at > cue.start():
                        add("отсъства", name, base + at)
                listing = 0
            elif _ABSENT_AFTER.search(sentence):
                for at, name in found:
                    add("отсъства", name, base + at)
                listing = 0
            elif _PRESENT.search(sentence):
                for at, name in found:
                    add("присъства", name, base + at)
                listing = _LOOK_AHEAD
            elif listing:
                for at, name in found:
                    add("присъства", name, base + at)
                # Точката може да е сложена пред самото изброяване.
                listing = listing - 1 if found or listing == _LOOK_AHEAD else 0
    return list(result.values())
