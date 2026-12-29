"""Езикова корекция на черновата с втори модел (напр. Gemma след Qwen).

Към модела отиват само текстовите полета под идентификатори — час, говорител,
гласуване и номера не стигат до него и не могат да се променят.

Поправката на едно поле се приема само ако е чисто езикова:

* числата и имената от речника са запазени;
* всяка заменена дума е форма на същата дума — двете имат общо ядро от поне
  3 букви и поне половината от по-късата, в началото поне на едната
  („Предлага“ → „Предложи“ и „прави“ → „направи“ минават, „Докладва“ →
  „Доложи“ и „забрани“ → „ограничения“ не минават) или е почти същата дълга
  дума (печатна грешка: „органиизирането“); думи с латински букви („Popита“) могат
  да се заменят свободно, защото и без това са грешни;
* добавени или махнати са само кратки служебни думи (до 3 букви: „със“, „на“).

Иначе полето остава оригинално, а предложението отива в списъка за преглед
заедно със съмненията на самия модел. Тънки промени в смисъла на същия корен
(„означава“ → „означи“) предпазителят не хваща — затова секретарят вижда всяка
приета поправка като разлика „преди → след“.
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

from pydantic import BaseModel

from sekretar.llm import LlmClient
from sekretar.schema import Протокол

PROOFREAD_PROMPT: str = """Ти си коректор на официални документи на български език. Получаваш JSON със списък от текстове от чернова на протокол.

Разрешено е САМО да промениш формата на дума, която вече е в текста:
- правопис и граматика (род, число, членуване, съгласуване);
- глаголно време и лице: минало свършено време, трето лице, със същия глагол („предлага“ → „предложи“, „посочва“ → „посочи“); без преизказни форми;
- думи с латински букви в кирилски думи („Popита“ → „Попита“);
- добавяне или махане на кратка служебна дума („съгласие становището“ → „съгласие със становището“).

Забранено е:
- да замениш дума с друга дума или синоним („докладва“ → „доложи“, „смята“ → „счита“);
- да смениш глагола с глагол с друго значение („означава“ → „означи“);
- да преформулираш изречение, да добавяш или махаш информация;
- да променяш имена, числа, дати, членове на закони и цитати.

Ако не си сигурен дали промяна запазва смисъла, НЕ я прави: остави думата както е и опиши съмнението в „съмнение“ (кратко, коя дума и защо). Ако текстът е правилен, върни го без промяна и „съмнение“: null.

Върни същия списък със същите „id“, поправения „текст“ и „съмнение“."""

_NUMBER_RE = re.compile(r"\d+")
_TOKEN_RE = re.compile(r"\w+|[^\w\s]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_SHORT = 3


class _Текст(BaseModel):
    id: str
    текст: str


class Текстове(BaseModel):
    """Списък от текстове за корекция (вход на модела)."""

    текстове: list[_Текст]


class _Поправка(BaseModel):
    id: str
    текст: str
    съмнение: str | None = None


class Поправки(BaseModel):
    """Отговорът на модела: поправените текстове и съмненията му."""

    текстове: list[_Поправка]


class ЗаПреглед(BaseModel):
    """Едно място, което секретарят трябва да провери (и евентуално да преслуша)."""

    id: str
    вид: str  # „поправка“, „отхвърлена“, „съмнение“, „липсва“ или „второ мнение“
    час: str | None = None
    говорител: str | None = None
    преди: str
    след: str | None = None
    причина: str | None = None
    прегледано: bool = False  # отбелязва го секретарят


def _texts(протокол: Протокол) -> dict[str, str]:
    """Текстовите полета на протокола под стабилни идентификатори."""
    result: dict[str, str] = {}
    for точка in протокол.точки:
        if точка.обсъждане:
            result[f"т{точка.номер}.обсъждане"] = точка.обсъждане
        for k, решение in enumerate(точка.решения, start=1):
            result[f"т{точка.номер}.решение{k}"] = решение.текст
            if решение.предложение:
                result[f"т{точка.номер}.предложение{k}"] = решение.предложение
        for i, изказване in enumerate(точка.изказвания, start=1):
            result[f"т{точка.номер}.изказване{i}"] = изказване.резюме
    return result


def _where(протокол: Протокол) -> dict[str, tuple[str, str]]:
    """Час и говорител за идентификаторите на изказванията."""
    return {
        f"т{точка.номер}.изказване{i}": (изказване.час, изказване.говорител)
        for точка in протокол.точки
        for i, изказване in enumerate(точка.изказвания, start=1)
    }


def same_word(a: str, b: str) -> bool:
    """Дали ``b`` е форма на същата дума като ``a`` (по общо ядро)."""
    if _LATIN_RE.search(a):
        return _LATIN_RE.search(b) is None
    if not (a.isalpha() and b.isalpha()):
        return a == b
    x, y = a.casefold(), b.casefold()
    matcher = SequenceMatcher(None, x, y, autojunk=False)
    # Почти еднакви дълги думи — поправка на печатна грешка („органиизирането“).
    if min(len(x), len(y)) >= 6 and matcher.ratio() >= 0.85:
        return True
    match = matcher.find_longest_match(0, len(x), 0, len(y))
    # Ядрото е в началото поне на едната дума: така минава представка
    # („прави“ → „направи“), но не и случайно общо парче („забРАНИ“ → „огРАНИчения“).
    return match.size >= max(_SHORT, (min(len(x), len(y)) + 1) // 2) and 0 in (match.a, match.b)


def _is_minor(token: str) -> bool:
    return len(token) <= _SHORT or not any(c.isalnum() for c in token)


def word_changes(original: str, fixed: str) -> list[str]:
    """Недопустимите замени на думи („Докладва“ → „Доложи“); празно — поправката е езикова."""
    a, b = _TOKEN_RE.findall(original), _TOKEN_RE.findall(fixed)
    bad: list[str] = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        old = [t for t in a[i1:i2] if not _is_minor(t)]
        new = [t for t in b[j1:j2] if not _is_minor(t)]
        # Счупена дума с латиница („работнатаgroupта“) може да стане и две думи,
        # стига поправката вече да е изцяло на кирилица.
        if old and all(_LATIN_RE.search(t) for t in old) and not any(_LATIN_RE.search(t) for t in new):
            continue
        if len(old) != len(new) or not all(same_word(x, y) for x, y in zip(old, new)):
            bad.append(f"„{' '.join(a[i1:i2])}“ → „{' '.join(b[j1:j2])}“")
    return bad


def rejection_reason(original: str, fixed: str, glossary: list[str]) -> str | None:
    """Причина да се отхвърли поправката или ``None``, ако е чисто езикова."""
    if Counter(_NUMBER_RE.findall(original)) != Counter(_NUMBER_RE.findall(fixed)):
        return "променени числа"
    for term in glossary:
        if original.count(term) > fixed.count(term):
            return f"изчезнало име/термин „{term}“"
    bad = word_changes(original, fixed)
    if bad:
        return "заменени думи: " + ", ".join(bad)
    return None


def proofread(
    client: LlmClient, протокол: Протокол, glossary: list[str] | None = None
) -> tuple[Протокол, list[ЗаПреглед]]:
    """Връща коригирано копие на протокола и списъка за преглед.

    Списъкът съдържа всяка приета поправка (за да се види разликата), всяка
    отхвърлена поправка и всяко съмнение на модела.
    """
    originals = _texts(протокол)
    if not originals:
        return протокол.model_copy(deep=True), []
    payload = Текстове(текстове=[_Текст(id=k, текст=v) for k, v in originals.items()])
    answer = client.complete_json(PROOFREAD_PROMPT, payload.model_dump_json(indent=1), Поправки)
    fixed = {t.id: t for t in answer.текстове if t.id in originals}
    where = _where(протокол)

    review: list[ЗаПреглед] = []
    accepted: dict[str, str] = {}
    for key, original in originals.items():
        час, говорител = where.get(key, (None, None))
        item = {"id": key, "час": час, "говорител": говорител, "преди": original}
        поправка = fixed.get(key)
        if поправка is None:
            review.append(ЗаПреглед(вид="липсва", причина="моделът не върна текста", **item))
            continue
        if поправка.съмнение:
            review.append(ЗаПреглед(вид="съмнение", след=поправка.текст, причина=поправка.съмнение, **item))
        if поправка.текст == original:
            continue
        reason = rejection_reason(original, поправка.текст, glossary or [])
        if reason:
            review.append(ЗаПреглед(вид="отхвърлена", след=поправка.текст, причина=reason, **item))
            continue
        accepted[key] = поправка.текст
        review.append(ЗаПреглед(вид="поправка", след=поправка.текст, **item))

    result = протокол.model_copy(deep=True)
    for точка in result.точки:
        key = f"т{точка.номер}.обсъждане"
        if key in accepted:
            точка.обсъждане = accepted[key]
        for k, решение in enumerate(точка.решения, start=1):
            решение.текст = accepted.get(f"т{точка.номер}.решение{k}", решение.текст)
            if решение.предложение:
                решение.предложение = accepted.get(f"т{точка.номер}.предложение{k}", решение.предложение)
        for i, изказване in enumerate(точка.изказвания, start=1):
            key = f"т{точка.номер}.изказване{i}"
            if key in accepted:
                изказване.резюме = accepted[key]
    return result, review


def changed_fields(before: Протокол, after: Протокол) -> int:
    """Колко текстови полета са различни — за отчета на eval-а."""
    a, b = _texts(before), _texts(after)
    return sum(a[k] != b.get(k) for k in a)


def format_review(review: list[ЗаПреглед]) -> str:
    """Текстов списък за секретаря: първо съмнителното, после приетите поправки."""
    order = {"липсва": 0, "отхвърлена": 1, "съмнение": 2, "поправка": 3}
    labels = {
        "липсва": "НЕ Е ПРОВЕРЕНО",
        "отхвърлена": "ОТХВЪРЛЕНА ПОПРАВКА",
        "съмнение": "СЪМНЕНИЕ НА КОРЕКТОРА",
        "поправка": "поправка",
    }
    lines: list[str] = []
    for item in sorted(review, key=lambda r: order[r.вид]):
        where = f"[{item.час}] {item.говорител}" if item.час else item.id
        lines.append(f"- {labels[item.вид]} — {where}")
        if item.причина:
            lines.append(f"    причина: {item.причина}")
        lines.append(f"    преди: {item.преди}")
        if item.след is not None and item.след != item.преди:
            lines.append(f"    след:  {item.след}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Команден ред: чернова -> коригирана чернова + списък за преглед."""
    import argparse
    import os
    import sys
    from pathlib import Path

    from sekretar.checks import check_audio
    from sekretar.glossary import load_glossary
    from sekretar.llm import LlmError, OpenAICompatClient
    from sekretar.transcript import load_transcript

    parser = argparse.ArgumentParser(
        prog="python -m sekretar.proofread",
        description="Езикова корекция на чернова с втори модел и списък за преглед и преслушване.",
    )
    parser.add_argument("draft", metavar="DRAFT.json")
    parser.add_argument("-o", "--output", required=True, metavar="OUT.json")
    parser.add_argument("--model", required=True)
    parser.add_argument("--base-url", default=os.environ.get("SEKRETAR_LLM_BASE_URL", "http://127.0.0.1:8888/v1"))
    parser.add_argument("--glossary", metavar="GLOSSARY.txt")
    parser.add_argument("--transcript", metavar="TRANSCRIPT.json", help="за списъка „преслушайте“")
    parser.add_argument("--review", metavar="REVIEW.txt", help="запиши списъка за преглед във файл")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    try:
        before = Протокол.model_validate_json(Path(args.draft).read_text(encoding="utf-8"))
        glossary = load_glossary(args.glossary).terms() if args.glossary else None
        client = OpenAICompatClient(base_url=args.base_url, model=args.model,
                                    api_key=os.environ.get("SEKRETAR_LLM_API_KEY"),
                                    timeout=1800, temperature=None)
        after, review = proofread(client, before, glossary)
    except (OSError, ValueError, LlmError) as exc:
        print(f"Грешка при корекцията: {exc}", file=sys.stderr)
        return 1

    Path(args.output).write_text(after.model_dump_json(indent=2) + "\n", encoding="utf-8")
    text = "КОРЕКЦИЯ\n" + (format_review(review) or "- няма промени")
    if args.transcript:
        listen = check_audio(after, load_transcript(args.transcript), glossary=glossary)
        text += "\n\nПРЕСЛУШАЙТЕ\n" + ("\n".join(f"- {w}" for w in listen) or "- няма")
    if args.review:
        Path(args.review).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
