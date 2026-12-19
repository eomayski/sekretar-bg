"""Езикова корекция на черновата с втори модел (напр. Gemma след Qwen).

Към модела отиват само текстовите полета под идентификатори — час, говорител,
гласуване и номера не стигат до него и не могат да се променят. Поправката
се приема само ако запазва числата и имената от речника; иначе остава
оригиналът и се връща предупреждение за секретаря.
"""

from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel

from sekretar.llm import LlmClient
from sekretar.schema import Протокол

PROOFREAD_PROMPT: str = """Ти си коректор на официални документи на български език. Получаваш JSON със списък от текстове от чернова на протокол. Поправи в тях само:
- правописни и граматични грешки;
- думи с латински букви в кирилски думи („Popита“ → „Попита“) и думи на чужд език, които имат точен български превод;
- глаголни форми: минало свършено време, трето лице („предложи“, „посочи“), без преизказни форми.

Не променяй смисъла, имената, числата, датите, членовете на закони и цитатите. Не добавяй и не премахвай информация. Ако текстът е правилен, върни го без промяна.

Върни същия списък със същите „id“ и поправения „текст“."""

_NUMBER_RE = re.compile(r"\d+")


class _Текст(BaseModel):
    id: str
    текст: str


class Текстове(BaseModel):
    """Списък от текстове за корекция (вход и изход на модела)."""

    текстове: list[_Текст]


def _texts(протокол: Протокол) -> dict[str, str]:
    """Текстовите полета на протокола под стабилни идентификатори."""
    result: dict[str, str] = {}
    for точка in протокол.точки:
        for field in ("обсъждане", "предложение", "решение"):
            value = getattr(точка, field)
            if value:
                result[f"т{точка.номер}.{field}"] = value
        for i, изказване in enumerate(точка.изказвания, start=1):
            result[f"т{точка.номер}.изказване{i}"] = изказване.резюме
    return result


def _safe(original: str, fixed: str, glossary: list[str]) -> str | None:
    """Причина да се отхвърли поправката или ``None``, ако е безопасна."""
    if Counter(_NUMBER_RE.findall(original)) != Counter(_NUMBER_RE.findall(fixed)):
        return "променени числа"
    for term in glossary:
        if original.count(term) > fixed.count(term):
            return f"изчезнало име/термин „{term}“"
    return None


def proofread(
    client: LlmClient, протокол: Протокол, glossary: list[str] | None = None
) -> tuple[Протокол, list[str]]:
    """Връща коригирано копие на протокола и предупрежденията за отхвърлени поправки."""
    originals = _texts(протокол)
    if not originals:
        return протокол.model_copy(deep=True), []
    payload = Текстове(текстове=[_Текст(id=k, текст=v) for k, v in originals.items()])
    answer = client.complete_json(
        PROOFREAD_PROMPT, payload.model_dump_json(indent=1), Текстове
    )
    fixed = {t.id: t.текст for t in answer.текстове if t.id in originals}

    warnings: list[str] = []
    accepted: dict[str, str] = {}
    for key, original in originals.items():
        new = fixed.get(key)
        if new is None:
            warnings.append(f"{key}: моделът не върна текста; оставен е оригиналът.")
            continue
        reason = _safe(original, new, glossary or [])
        if reason:
            warnings.append(f"{key}: поправката е отхвърлена ({reason}).")
            continue
        accepted[key] = new

    result = протокол.model_copy(deep=True)
    for точка in result.точки:
        for field in ("обсъждане", "предложение", "решение"):
            key = f"т{точка.номер}.{field}"
            if key in accepted:
                setattr(точка, field, accepted[key])
        for i, изказване in enumerate(точка.изказвания, start=1):
            key = f"т{точка.номер}.изказване{i}"
            if key in accepted:
                изказване.резюме = accepted[key]
    return result, warnings


def changed_fields(before: Протокол, after: Протокол) -> int:
    """Колко текстови полета са различни — за отчета на eval-а."""
    a, b = _texts(before), _texts(after)
    return sum(a[k] != b.get(k) for k in a)


__all__ = ["PROOFREAD_PROMPT", "Текстове", "changed_fields", "proofread"]
