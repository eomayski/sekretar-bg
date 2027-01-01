"""Какво наистина е чуто там, където KenLM е отрязал име или съкращение е казано по букви.

KenLM избира по-честата дума и понякога реже края на рядко име: „Тетилови“ → „Тети“,
„АПИС“ → „АПИ“. Съкращенията на английски излизат като срички: CCBE е „си си би“. Без
бележка моделът за черновата ги приема за чути или ги заменя с нещо познато от речника.
"""

from __future__ import annotations

import re

from sekretar.numbers import _LEXICON
from sekretar.transcript import Word

# Известни международни съкращения; останалите идват от речника на организацията.
ACRONYMS = ("CCBE", "UIA", "ECHR", "GDPR", "PDF")
_LETTERS = {
    "ей": "a", "би": "b", "си": "c", "сис": "cc", "ди": "d", "и": "e", "еф": "f", "джи": "g", "ейч": "h", "ай": "i",
    "джей": "j", "кей": "k", "ел": "l", "ем": "m", "ен": "n", "о": "o", "пи": "p", "кю": "q", "ар": "r", "ес": "s",
    "ти": "t", "ю": "u", "ви": "v", "екс": "x", "уай": "y", "зед": "z",
}
# Тези срички са и обикновени български думи.
_EVERYDAY = {"би", "си", "и", "о", "ти", "ви"}
_MIN_CUT = 3  # „Сега“ → „Се“ и „Христовв“ → „Христов“ не са отрязани имена
_NOTE_RE = re.compile(r"\s*\[(?:или|по букви): [^\]]*\]")


def _core(text: str | None) -> str:
    return re.sub(r"^\W+|\W+$", "", text or "")


def strip_notes(text: str) -> str:
    """Маха бележките, ако моделът ги е преписал."""
    return _NOTE_RE.sub("", text)


_MONTH = r"(януари|февруари|март|април|май|юни|юли|август|септември|октомври|ноември|декември)"
_YEAR_RE = re.compile(rf"\b{_MONTH} (20\d\d)\b", re.I)
_DAY = r"\d{1,2}(?:-?(?:ви|ри|ти|ми|и))?"
# Без изброените дни и периоди: „15 и 17 ноември“, „15–17 ноември“.
_DAY_RE = re.compile(rf"(?<![\d.,/])(?<!\d[–—-])(?<!\d [–—-] )(?<!\d и )(?<!\d до )(?<!\d или )({_DAY}) {_MONTH}\b", re.I)
_TOKEN_RE = re.compile(r"\d+|[^\W\d]+|[^\w\s]")
_BETWEEN_DAYS = {"и", "до", "или", "на", "-", "–", "—", ",", "ви", "ри", "ти", "ми"}


def keep_years(raw: str, edited: str) -> str:
    """Връща чутата година след месец: моделът понякога преписва „ноември 2026“ като 2024."""
    heard: dict[str, set[str]] = {}
    for month, year in _YEAR_RE.findall(raw):
        heard.setdefault(month.lower(), set()).add(year)

    def fix(m: re.Match[str]) -> str:
        years = heard.get(m[1].lower(), set())
        return m[0] if len(years) != 1 or m[2] in years else f"{m[1]} {next(iter(years))}"

    return _YEAR_RE.sub(fix, edited)


def _number(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    return _LEXICON[token][1] if token in _LEXICON else None


def _heard_days(raw: str) -> tuple[dict[str, set[int]], set[int]]:
    """Дните, казани пред всеки месец, и всички числа в откъса (и сборовете „двайсет и шест“)."""
    tokens = [t.lower() for t in _TOKEN_RE.findall(raw)]
    numbers = [_number(t) for t in tokens]
    everything = {n for n in numbers if n is not None}
    for i, n in enumerate(numbers):
        if n in (20, 30):
            rest = next((m for m in numbers[i + 1 : i + 3] if m is not None), None)
            if rest is not None and 0 < rest < 10:
                everything.add(n + rest)
    days: dict[str, set[int]] = {}
    for i, token in enumerate(tokens):
        if not re.fullmatch(_MONTH, token):
            continue
        found: list[int] = []
        j = i - 1
        while j >= 0 and (numbers[j] is not None or tokens[j] in _BETWEEN_DAYS):
            if (n := numbers[j]) is not None:
                # „двайсет и шести“ е един ден
                joined = n in (20, 30) and found and found[-1] < 10 and not tokens[j].isdigit() and tokens[j + 1] == "и"
                if joined:
                    found[-1] += n
                else:
                    found.append(n)
            j -= 1
        days.setdefault(token, set()).update(found)
    return days, everything


def keep_days(raw: str, edited: str) -> str:
    """Връща чутия ден: един от моделите преписа „седемнайсти ноември“ като „15 ноември“.

    Само ако пред този месец в откъса е казан един-единствен ден, а написаният не се чува никъде в него.
    """
    days, everything = _heard_days(raw)

    def fix(m: re.Match[str]) -> str:
        heard = days.get(m[2].lower(), set())
        written = int(re.match(r"\d+", m[1])[0])
        if len(heard) != 1 or written in everything or not 1 <= (day := next(iter(heard))) <= 31:
            return m[0]
        return f"{day} {m[2]}"

    return _DAY_RE.sub(fix, edited)


def keep_dates(raw: str, edited: str) -> str:
    """Денят и годината след редакцията остават чутите."""
    return keep_years(raw, keep_days(raw, edited))


def _cut_names(words: list[Word], glossary: list[str]) -> dict[int, str]:
    known = {w for term in glossary for w in re.findall(r"[\w-]+", term) if w[:1].isupper() and len(w) >= 3}
    common = {_core(w.word).lower() for w in words if w.word[:1].islower()}
    result: dict[int, str] = {}
    for i, word in enumerate(words):
        heard, now = _core(word.orig), _core(word.word)
        cut = len(heard) - len(now)
        if not re.fullmatch(r"[\w-]+", heard) or not heard[:1].isupper() or cut < 1 or not now:
            continue
        if not heard.lower().startswith(now.lower()) or now.lower().endswith(heard[len(now):].lower()):
            continue  # „Колегалега“ → „Колега“ е запъване
        if heard in known and now not in known:
            result[i] = word.word.replace(now, heard, 1)
        elif cut >= _MIN_CUT and now not in known and now.lower() not in common:
            result[i] = f"{word.word} [или: {heard}]"
    return result


def _spelled(words: list[Word], glossary: list[str]) -> dict[int, str]:
    known = {w.lower(): w for term in (*ACRONYMS, *glossary) for w in re.findall(r"\b[A-Z]{3,}\b", term)}
    cores = [_core(w.word).lower() for w in words]
    result: dict[int, str] = {}
    i = 0
    while i < len(cores):
        end = i
        while end < len(cores) and cores[end] in _LETTERS:
            end += 1
            if words[end - 1].word.endswith((".", ",", "?", "!")):
                break
        run = cores[i:end]
        said = "".join(_LETTERS[c] for c in run)
        # „те ще си“ и „бих ти ви“ не са съкращения; „си си би“ е.
        if len(said) >= 3 and (set(run) - _EVERYDAY or said.startswith("cc")):
            if said not in known and run[-1] == "и" and len(said) > 3:
                end, said = end - 1, said[:-1]  # съюзът след съкращението
            if said not in known and said[0] == "e" and said[1:] in known:
                said = said[1:]  # „… и ю ай ей“
            # Последната буква често се слива със следващата дума.
            found = [known[said]] if said in known else [v for k, v in known.items() if k[:-1] == said]
            name = found[0] if len(found) == 1 else said.upper()
            result[end - 1] = f"{words[end - 1].word} [по букви: {name}]"
        i = max(end, i + 1)
    return result


def heard_notes(words: list[Word], glossary: list[str] | None = None) -> dict[int, str]:
    """Новият текст на думите, при които чутото се губи — по номер на дума."""
    return _cut_names(words, glossary or []) | _spelled(words, glossary or [])
