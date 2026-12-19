"""Превръщане на изписани с думи числа в цифри (стъпка 4 от pipeline-а).

bgmasr изписва числата с думи, както са изговорени, включително разговорни
форми („двайсет“, „четирсет“, „педесет“) и стотици в две думи („осем стотин“).

Правила:

* поредица от две и повече числови думи става цифри: „сто двайсет и пет“ → „125“;
* една дума става цифри само при стойност поне 10 („десет“ → „10“, „пет“ остава);
* съставно редно число завършва числото и става само цифри:
  „трийсет и първи юли“ → „31 юли“, „две хиляди двайсет и трета“ → „2023“;
  редно число от една дума („първо“, „втора“) остава дума;
* бройните форми за лица („двама“, „трима“) не са числа;
* „и“ свързва само по-малък следващ разред: „четирсет и едно и четирсет и
  две“ → „41 и 42“;
* пунктуация след дума прекъсва числото; хилядите не се разделят („100000“).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_LEADING = "„\"«("
_TRAILING = ",.;:!?“\"»)…"

_UNITS: dict[str, int] = {
    "нула": 0, "един": 1, "една": 1, "едно": 1, "два": 2, "две": 2, "три": 3,
    "четири": 4, "пет": 5, "шест": 6, "седем": 7, "осем": 8, "девет": 9,
}
_TEENS: dict[str, int] = {
    "десет": 10,
    "единадесет": 11, "единайсет": 11,
    "дванадесет": 12, "дванайсет": 12,
    "тринадесет": 13, "тринайсет": 13,
    "четиринадесет": 14, "четиринайсет": 14,
    "петнадесет": 15, "петнайсет": 15,
    "шестнадесет": 16, "шестнайсет": 16,
    "седемнадесет": 17, "седемнайсет": 17,
    "осемнадесет": 18, "осемнайсет": 18,
    "деветнадесет": 19, "деветнайсет": 19,
}
_TENS: dict[str, int] = {
    "двадесет": 20, "двайсет": 20,
    "тридесет": 30, "трийсет": 30,
    "четиридесет": 40, "четирийсет": 40, "четирсет": 40,
    "петдесет": 50, "педесет": 50,
    "шестдесет": 60, "шейсет": 60,
    "седемдесет": 70,
    "осемдесет": 80,
    "деветдесет": 90, "деведесет": 90,
}
_HUNDREDS: dict[str, int] = {
    "сто": 100, "двеста": 200, "триста": 300, "четиристотин": 400,
    "петстотин": 500, "шестстотин": 600, "седемстотин": 700,
    "осемстотин": 800, "деветстотин": 900,
}
_SCALES: dict[str, int] = {
    "хиляди": 1000,
    "милион": 1_000_000, "милиона": 1_000_000,
    "милиард": 1_000_000_000, "милиарда": 1_000_000_000,
}
_ORDINAL_UNIT_STEMS: dict[str, int] = {
    "първ": 1, "втор": 2, "трет": 3, "четвърт": 4, "пет": 5, "шест": 6,
    "седм": 7, "осм": 8, "девет": 9,
}
_ORDINAL_ENDINGS: tuple[str, ...] = ("и", "а", "о", "ия", "ият", "ата", "ото", "ите")

# Слот в една група под 1000: стотици, десетици, единици.
_HUNDREDS_SLOT, _TENS_SLOT, _UNITS_SLOT = 1, 2, 3


def _build_lexicon() -> dict[str, tuple[str, int]]:
    """Речник дума -> (вид, стойност), построен веднъж при зареждане."""
    lexicon: dict[str, tuple[str, int]] = {}
    for stem, value in _ORDINAL_UNIT_STEMS.items():
        for ending in _ORDINAL_ENDINGS:
            lexicon[stem + ending] = ("ord_unit", value)
    for word, value in _TEENS.items():
        stems = [word]
        if word.endswith("найсет"):
            stems.append(word.removesuffix("сет") + "ст")  # „шестнайсти“
        for stem in stems:
            for ending in _ORDINAL_ENDINGS:
                lexicon[stem + ending] = ("ord_teen", value)
    for word, value in _TENS.items():
        for ending in _ORDINAL_ENDINGS:
            lexicon[word + ending] = ("ord_ten", value)
    lexicon.update({w: ("unit", v) for w, v in _UNITS.items()})
    lexicon.update({w: ("teen", v) for w, v in _TEENS.items()})
    lexicon.update({w: ("ten", v) for w, v in _TENS.items()})
    lexicon.update({w: ("hundred", v) for w, v in _HUNDREDS.items()})
    lexicon.update({w: ("scale", v) for w, v in _SCALES.items()})
    lexicon["хиляда"] = ("thousand", 1000)
    return lexicon


_LEXICON = _build_lexicon()


@dataclass
class _Token:
    """Дума, разделена на водеща пунктуация, ядро и крайна пунктуация."""

    lead: str
    core: str
    trail: str

    @classmethod
    def parse(cls, word: str) -> _Token:
        start = len(word) - len(word.lstrip(_LEADING))
        end = len(word.rstrip(_TRAILING))
        if end < start:
            return cls(word, "", "")
        return cls(word[:start], word[start:end].lower(), word[end:])


@dataclass
class _Number:
    """Разпознато число: края на поредицата (изключително) и стойността."""

    end: int
    value: int
    words: int
    ordinal: bool


def _parse_number(tokens: list[_Token], start: int) -> _Number | None:
    """Най-дългото число, което започва от ``tokens[start]``, или ``None``."""
    total, group, slot = 0, 0, 0
    last_scale = 10**12
    words = 0
    best: _Number | None = None
    i = start
    while i < len(tokens):
        token = tokens[i]
        if i > start and (token.lead or tokens[i - 1].trail):
            break
        connector = 0
        if token.core == "и" and words and not token.trail and i + 1 < len(tokens):
            if tokens[i + 1].lead:
                break
            connector = 1
            token = tokens[i + 1]
        kind, value = _LEXICON.get(token.core, ("", 0))
        pos = i + connector
        used = 1
        ordinal = kind.startswith("ord_")

        if kind == "unit" and value >= 4 and slot < _HUNDREDS_SLOT and not token.trail \
                and pos + 1 < len(tokens) and tokens[pos + 1].core == "стотин":
            group += value * 100
            slot = _HUNDREDS_SLOT
            used = 2
        elif kind in ("unit", "ord_unit") and slot < _UNITS_SLOT:
            group += value
            slot = _UNITS_SLOT
        elif kind in ("teen", "ord_teen") and slot < _TENS_SLOT:
            group += value
            slot = _UNITS_SLOT
        elif kind in ("ten", "ord_ten") and slot < _TENS_SLOT:
            group += value
            slot = _TENS_SLOT
        elif kind == "hundred" and slot < _HUNDREDS_SLOT:
            group += value
            slot = _HUNDREDS_SLOT
        elif kind == "thousand" and 1000 < last_scale:
            total += (group or 1) * 1000
            group, slot, last_scale = 0, 0, 1000
        elif kind == "scale" and value < last_scale and (group or value > 1000):
            total += (group or 1) * value
            group, slot, last_scale = 0, 0, value
        else:
            break

        i = pos + used
        words += used
        best = _Number(i, total + group, words, ordinal)
        if ordinal or tokens[i - 1].trail:
            break
    return best


def normalize_numbers(text: str) -> str:
    """Заменя изписаните с думи числа в ``text`` с цифри."""
    parts = re.split(r"(\s+)", text)
    # Думите са на четните позиции (между тях са интервалите).
    words = parts[0::2]
    tokens = [_Token.parse(w) for w in words]
    out: list[str] = []
    i = 0
    while i < len(tokens):
        number = _parse_number(tokens, i) if tokens[i].core else None
        replace = number is not None and (
            number.words >= 2 or (not number.ordinal and number.value >= 10)
        )
        if number is not None and replace:
            out.append(f"{tokens[i].lead}{number.value}{tokens[number.end - 1].trail}")
            i = number.end
        else:
            out.append(words[i])
            i += 1
        if i < len(tokens):
            out.append(parts[2 * i - 1])
    return "".join(out)
