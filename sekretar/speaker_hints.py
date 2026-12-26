"""Предположения кой говори — по самия разговор.

Председателят дава думата по име („Заповядайте, колега Петров“) и после
благодари („Благодаря на колегата Петров“). Името преди смяната на говорителя
сочи следващия глас, а благодарността след нея — предишния. Това е само
подсказка с цитати за секретаря: никога не се записва като име без него.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from sekretar.transcript import Transcript

_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
_THANKS = {"благодаря", "благодарим", "благодарност", "мерси"}
# „след това колегата Петров“ и „каза колегата Петров“ не дават думата на Петров.
_NOT_NOW = {"след", "после", "каза", "казаха", "предлага", "предложи", "според", "от", "с", "със", "на"}
_TAIL_WORDS = 14
_HEAD_WORDS = 12
_AFTER_NAME = 6
MIN_VOTES = 1


@dataclass
class Цитат:
    секунда: float
    текст: str


@dataclass
class Предположение:
    име: str
    цитати: list[Цитат]


def _mentions(tokens: list[str], names: list[str]) -> list[tuple[int, int, str]]:
    """(начало, край, име) на споменатите хора. Обща фамилия се брои само с малкото име."""
    surnames = Counter(n.split()[-1].lower() for n in names if n.split())
    found = []
    for name in names:
        parts = [p.lower() for p in _TOKEN.findall(name)]
        if not parts:
            continue
        for i, token in enumerate(tokens):
            if token.lower() != parts[-1] or not token[0].isupper():
                continue
            full = len(parts) > 1 and i > 0 and tokens[i - 1].lower() == parts[0]
            other_first = i > 0 and tokens[i - 1][0].isupper() and not full and tokens[i - 1].lower() not in (
                "колега", "колегата", "адвокат", "господин", "госпожа", "г", "да", "благодаря", "заповядайте")
            if full or (surnames[parts[-1]] == 1 and not other_first):
                found.append((i - 1 if full else i, i, name))
    return sorted(found)


def _invited(tail: list[str], names: list[str]) -> str | None:
    """Кого кани краят на изказването: последното име, ако не е благодарност или разказ."""
    found = _mentions(tail, names)
    if not found:
        return None
    start, end, name = found[-1]
    before = {t.lower() for t in tail[max(0, start - 3):start]}
    if "думата" in {t.lower() for t in tail[max(0, start - 5):start]}:
        before.discard("на")  # „давам думата на колегата Петров“
    if before & (_THANKS | _NOT_NOW) or len(tail) - 1 - end > _AFTER_NAME:
        return None
    return name


def _thanked(head: list[str], names: list[str]) -> str | None:
    """На кого благодари началото на изказването."""
    for start, _, name in _mentions(head, names):
        if {t.lower() for t in head[max(0, start - 3):start]} & _THANKS:
            return name
    return None


def suggest(transcript: Transcript, names: list[str]) -> dict[str, Предположение]:
    """По едно предположение за етикет, където поне ``MIN_VOTES`` места сочат същото име."""
    votes: dict[str, dict[str, list[Цитат]]] = defaultdict(lambda: defaultdict(list))
    turns = [t for t in transcript.turns if t.text.strip()]
    for a, b in zip(turns, turns[1:]):
        if a.speaker == b.speaker:
            continue
        tail, head = _TOKEN.findall(a.text)[-_TAIL_WORDS:], _TOKEN.findall(b.text)[:_HEAD_WORDS]
        if name := _invited(tail, names):
            votes[b.speaker][name].append(Цитат(max(a.start, a.end - 6), "… " + " ".join(a.text.split()[-_TAIL_WORDS:])))
        if name := _thanked(head, names):
            votes[a.speaker][name].append(Цитат(b.start, " ".join(b.text.split()[:_HEAD_WORDS]) + " …"))

    result: dict[str, Предположение] = {}
    for speaker, by_name in votes.items():
        ranked = sorted(by_name.items(), key=lambda item: -len(item[1]))
        second = len(ranked[1][1]) if len(ranked) > 1 else 0
        name, quotes = ranked[0]
        if len(quotes) >= MIN_VOTES and len(quotes) >= 2 * second:
            result[speaker] = Предположение(name, quotes)
    return result
