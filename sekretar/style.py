"""Оформление на стенографския протокол като в официалните протоколи.

Моделът чува „член трийсет и шест, алинея четвърта“ и „тая наредба“ и ги пише
ту така, ту иначе. Правилата тук не зависят от него: „чл. 36, ал. 4“, „тази
наредба“, „две или три дни“. Смисълът и самите числа не се променят.
"""

from __future__ import annotations

import re
from bisect import bisect_left

from sekretar.schema import СТЕНОГРАФСКИ, Протокол
from sekretar.transcript import Transcript, parse_timestamp

#: Разговорни форми, които стенографът винаги изписва книжовно.
SPOKEN = {"тая": "тази", "тоя": "този", "тия": "тези", "оная": "онази", "оня": "онзи", "ония": "онези", "тука": "тук"}

_ORDINALS = {"първ": 1, "втор": 2, "трет": 3, "четвърт": 4, "пет": 5, "шест": 6, "седм": 7, "осм": 8, "девет": 9, "десет": 10}
_ORDINAL = r"(?:първ|втор|трет|четвърт|пет|шест|седм|осм|девет|десет)(?:и|а|о|ия|ият|ата)"
_NUMBER = rf"(?:\d+[а-я]?\b|{_ORDINAL}\b)"
_SPOKEN_RE = re.compile(r"\b(" + "|".join(SPOKEN) + r")\b", re.IGNORECASE)
_ARTICLE_RE = re.compile(rf"\b([Чч])лен(?:ове)?\s+({_NUMBER})")
_PARAGRAPH_RE = re.compile(rf"\b([Аа])линеи?я?\s+({_NUMBER})")
_ITEM_RE = re.compile(rf"((?:чл|ал)\.\s*\d+[а-я]?\s*,?\s+)точка\s+({_NUMBER})", re.IGNORECASE)
_SECTION_RE = re.compile(rf"\bпараграф\s+({_NUMBER})", re.IGNORECASE)

_NUMERO_RE = re.compile(r"\bномер\s+(?=\d)", re.IGNORECASE)

_WORDS = {
    "1": ("един", "една", "едно"), "2": ("два", "две", "двама"), "3": ("три", "трима"), "4": ("четири", "четирима"),
    "5": ("пет", "петима"), "6": ("шест",), "7": ("седем",), "8": ("осем",), "9": ("девет",), "10": ("десет",),
}
_DIGIT_RE = re.compile(r"(?<![\d.,№§/–-])\b(10|[1-9])(?=\s+([а-я]+)\b)")
# След тях цифрата е номер, а не бройка.
_REFERENCE_RE = re.compile(
    r"(?:\b(?:чл|ал|т|стр|гл)\.|[№§]|\b(?:член|членове|алинея|точка|точки|глава|глави|раздел|раздели|параграф|страница|буква|номер|решение|приложение)"
    r"|\d\s*(?:,|и|или|до|-|–))\s*$", re.IGNORECASE)
# Преди тях се пише с цифри: дати, суми, мерки, препратки.
_UNITS = re.compile(
    r"(?:януари|февруари|март|април|май|юни|юли|август|септември|октомври|ноември|декември|"
    r"евро|лева|лв|процент\w*|хиляд\w*|милион\w*|г|ч|от|на|чл|член|ал|алинея|т|точка|по|в|с|и|до|се|при)$")


def _number(token: str) -> str:
    if token[0].isdigit():
        return token
    stem = max((s for s in _ORDINALS if token.lower().startswith(s)), key=len)
    return str(_ORDINALS[stem])


def _capital(match: re.Match[str]) -> str:
    word = SPOKEN[match[1].lower()]
    return word.capitalize() if match[1][0].isupper() else word


def _counts_in_words(text: str, heard: list[str]) -> str:
    """Бройките до 10 с думата, която е чута („2 дни“ → „два дни“, „2 точки“ → „две точки“)."""
    pairs: dict[str, list[str]] = {}
    for word, following in zip(heard, heard[1:]):
        pairs.setdefault(following, []).append(word)

    def spoken(match: re.Match[str]) -> str:
        following = match[2]
        before = text[: match.start()]
        if following != "или" and _UNITS.match(following) or _REFERENCE_RE.search(before) and not re.search(r"или\s*$", before):
            return match[1]
        found = {w for w in pairs.get(following, []) if w in _WORDS[match[1]]}
        if len(found) != 1:
            return match[1]
        word = found.pop()
        return word.capitalize() if not before.strip() or before.rstrip()[-1:] in ".?!\n" else word

    return _DIGIT_RE.sub(spoken, text)


def official(text: str, heard: list[str] | None = None) -> str:
    """Текстът в официалния вид; ``heard`` са разпознатите думи (малки букви) за бройките."""
    text = _ARTICLE_RE.sub(lambda m: f"{m[1]}л. {_number(m[2])}", text)
    text = _PARAGRAPH_RE.sub(lambda m: f"{m[1]}л. {_number(m[2])}", text)
    text = _ITEM_RE.sub(lambda m: f"{m[1]}т. {_number(m[2])}", text)
    text = _SECTION_RE.sub(lambda m: f"§ {_number(m[1])}", text)
    text = _NUMERO_RE.sub("№ ", text)
    text = _SPOKEN_RE.sub(_capital, text)
    return _counts_in_words(text, heard) if heard else text


def words_of(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def restyle(протокол: Протокол, transcript: Transcript | None = None) -> Протокол:
    """Готов протокол с оправено оформление (за чернови отпреди правилата)."""
    result = протокол.model_copy(deep=True)
    if протокол.вид != СТЕНОГРАФСКИ:
        return result
    starts = sorted({s for т in result.точки for и in т.изказвания if (s := parse_timestamp(и.час)) is not None})
    ends = dict(zip(starts, [*starts[1:], float("inf")]))
    words = sorted(transcript.words, key=lambda w: w.start) if transcript else []
    times = [w.start for w in words]
    for точка in result.точки:
        for изказване in точка.изказвания:
            start = parse_timestamp(изказване.час)
            heard = [] if start is None else [
                t for w in words[bisect_left(times, start - 1) : bisect_left(times, ends[start] + 1)]
                for t in words_of(w.word)]
            изказване.резюме = official(изказване.резюме, heard)
        for решение in точка.решения:
            решение.текст = official(решение.текст)
            решение.предложение = решение.предложение and official(решение.предложение)
    return result
