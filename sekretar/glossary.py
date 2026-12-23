"""Речник на организацията: имена и термини, и поправка на транскрипта по него.

Файлът е UTF-8 текст, по един термин на ред. След ``|`` могат да се изброят,
разделени със запетая, познатите грешни изписвания от разпознаването::

    # Членове на съвета
    Жана Кисьова | Кисел, Кисева
    САК | САЩ
    Закон за адвокатурата

Грешните изписвания са по една дума; при термин от няколко думи те заместват
последната му дума (обикновено фамилията).

Поправката е консервативна, защото протоколът е официален документ:
заменят се само изрично изброените грешни изписвания, с точно съвпадение на
главните и малките букви („Кисел“ се поправя, „кисел“ не).

Дума с главна буква, която се различава с точно една буква от дума от
речника със същата дължина (поне 6 букви), НЕ се заменя, а само се предлага
за добавяне в речника: в записа се споменават и хора извън речника
(„Евгений Начев“ не бива да стане „Евгения Начев“).

Всяка поправена дума пази предишното си изписване в ``orig``, както при
KenLM, за да може секретарят да я види.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

# Минимална дължина на дума за предложение с една различна буква.
FUZZY_MIN_LENGTH: int = 6

_WORD_RE = re.compile(r"^([^\w]*)([\w-]+)([^\w]*)$")


class Термин(BaseModel):
    """Един ред от речника: правилното изписване и познатите грешки."""

    термин: str
    грешни: list[str] = Field(default_factory=list)


class Речник(BaseModel):
    """Речник на една организация."""

    термини: list[Термин] = Field(default_factory=list)

    def terms(self) -> list[str]:
        """Правилните изписвания — за промпта на LLM."""
        return [t.термин for t in self.термини]


def parse_glossary(text: str) -> Речник:
    """Разбира текста на речника. Празните редове и тези с ``#`` се пропускат."""
    термини: list[Термин] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        term, _, aliases = line.partition("|")
        term = term.strip()
        if not term:
            continue
        грешни = [a.strip() for a in aliases.split(",") if a.strip()]
        термини.append(Термин(термин=term, грешни=грешни))
    return Речник(термини=термини)


def with_names(речник: Речник, имена: list[str]) -> Речник:
    """Речникът с добавени имена (членовете на органа), които още не са в него."""
    have = set(речник.terms())
    return Речник(термини=[*речник.термини, *(Термин(термин=n) for n in имена if n not in have)])


def load_glossary(path: str | Path) -> Речник:
    """Зарежда речник от UTF-8 текстов файл."""
    return parse_glossary(Path(path).read_text(encoding="utf-8"))


class Corrector:
    """Поправя отделни думи по речника."""

    def __init__(self, речник: Речник) -> None:
        self.aliases: dict[str, str] = {}
        self.known: set[str] = set()
        for t in речник.термини:
            term_words = t.термин.split()
            self.known.update(term_words)
            for alias in t.грешни:
                alias_words = alias.split()
                # Грешка от една дума към съответната дума от термина:
                # „Кисел“ към „Кисьова“ в „Жана Кисьова“ (последната дума).
                if len(alias_words) == 1:
                    self.aliases[alias] = term_words[-1] if len(term_words) > 1 else t.термин
        self._by_length: dict[int, list[str]] = {}
        for word in self.known:
            if len(word) >= FUZZY_MIN_LENGTH and word[:1].isupper():
                self._by_length.setdefault(len(word), []).append(word)

    def correct_core(self, core: str) -> str | None:
        """Връща поправката на една дума без пунктуация или ``None``."""
        if core in self.known:
            return None
        return self.aliases.get(core)

    def suggest_core(self, core: str) -> str | None:
        """Дума от речника, от която ``core`` се различава с една буква, или ``None``."""
        if core in self.known or core in self.aliases:
            return None
        if len(core) >= FUZZY_MIN_LENGTH and core[:1].isupper():
            matches = [
                w for w in self._by_length.get(len(core), [])
                if sum(a != b for a, b in zip(w, core)) == 1
            ]
            if len(matches) == 1:
                return matches[0]
        return None

    def correct_token(self, token: str) -> str | None:
        """Поправя дума с прилепена пунктуация („Кисел,“ → „Кисьова,“) или ``None``."""
        match = _WORD_RE.match(token)
        if not match:
            return None
        lead, core, trail = match.groups()
        fixed = self.correct_core(core)
        return None if fixed is None else f"{lead}{fixed}{trail}"

    def correct_text(self, text: str, changes: Counter[tuple[str, str]] | None = None) -> str:
        """Поправя всички думи в текст, като запазва интервалите."""
        parts = re.split(r"(\s+)", text)
        for i, part in enumerate(parts):
            if not part or part.isspace():
                continue
            fixed = self.correct_token(part)
            if fixed is not None:
                if changes is not None:
                    changes[(part, fixed)] += 1
                parts[i] = fixed
        return "".join(parts)


def apply_glossary(result: dict[str, Any], речник: Речник) -> Counter[tuple[str, str]]:
    """Поправя на място резултата на bgmasr (``text``, ``words``, ``turns``).

    Връща колко пъти е направена всяка замяна (по ``words``).
    """
    corrector = Corrector(речник)
    changes: Counter[tuple[str, str]] = Counter()
    for word in result.get("words", []):
        key = "w" if "w" in word else "word"
        fixed = corrector.correct_token(word[key])
        if fixed is not None:
            changes[(word[key], fixed)] += 1
            word.setdefault("orig", word[key])
            word[key] = fixed
    for turn in result.get("turns", []):
        turn["text"] = corrector.correct_text(turn["text"])
    if "text" in result:
        result["text"] = corrector.correct_text(result["text"])
    return changes


def suggest_corrections(result: dict[str, Any], речник: Речник) -> Counter[tuple[str, str]]:
    """Близки до речника думи в ``words``, които НЕ са поправени — за преглед."""
    corrector = Corrector(речник)
    suggestions: Counter[tuple[str, str]] = Counter()
    for word in result.get("words", []):
        match = _WORD_RE.match(word.get("w", word.get("word", "")))
        if match:
            core = match.group(2)
            candidate = corrector.suggest_core(core)
            if candidate is not None:
                suggestions[(core, candidate)] += 1
    return suggestions


def main(argv: list[str] | None = None) -> int:
    """Команден ред: транскрипт + речник -> поправен транскрипт."""
    parser = argparse.ArgumentParser(
        prog="python -m sekretar.glossary",
        description="Поправя имена и термини в транскрипт от bgmasr по речник.",
    )
    parser.add_argument("transcript", metavar="TRANSCRIPT.json")
    parser.add_argument("--glossary", required=True, metavar="GLOSSARY.txt")
    parser.add_argument("-o", "--output", required=True, metavar="OUT.json")
    args = parser.parse_args(argv)

    try:
        речник = load_glossary(args.glossary)
        result = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Грешка при четене на файла: {exc}", file=sys.stderr)
        return 1

    changes = apply_glossary(result, речник)
    Path(args.output).write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"Поправени думи: {sum(changes.values())}", file=sys.stderr)
    for (old, new), count in changes.most_common():
        print(f"  {count:4d}  {old} → {new}", file=sys.stderr)
    suggestions = suggest_corrections(result, речник)
    if suggestions:
        print("Предложения (не са приложени; добавете ги в речника след проверка):", file=sys.stderr)
        for (old, new), count in suggestions.most_common():
            print(f"  {count:4d}  {old} → {new}?", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
