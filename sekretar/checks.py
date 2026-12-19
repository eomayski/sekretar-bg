"""Автоматични проверки на черновата преди преглед от секретаря.

Проверките не поправят нищо — само връщат предупреждения, които редакторът
показва до съответното поле. Повторно пускане на LLM заради тях е скъпо
(локалният модел работи 10–20 минути), затова решението е на човека.
"""

from __future__ import annotations

import re

from sekretar.schema import Протокол
from sekretar.transcript import Transcript, format_timestamp

# Дума на латиница от поне три букви — признак за отклонение към друг език
# („работната groupe“). Термините от речника (UIA и т.н.) са разрешени.
_LATIN_RE = re.compile(r"\b[A-Za-z]{3,}\b")
# Дума, в която кирилица и латиница са смесени („Popита“, „недовeждане“) —
# такава дума е винаги грешка, дори с една латинска буква.
_WORD_RE = re.compile(r"\w+")
_HAS_LATIN = re.compile(r"[A-Za-z]")
_HAS_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def check_statements(
    протокол: Протокол,
    transcript: Transcript,
    speaker_names: dict[str, str] | None = None,
) -> list[str]:
    """Проверява, че всяко изказване сочи ред от транскрипта със същия говорител."""
    names = speaker_names or {}
    by_time: dict[str, set[str]] = {}
    for turn in transcript.turns:
        if turn.text.strip():
            by_time.setdefault(format_timestamp(turn.start), set()).add(
                names.get(turn.speaker, turn.speaker)
            )
    warnings: list[str] = []
    for точка in протокол.точки:
        for изказване in точка.изказвания:
            speakers = by_time.get(изказване.час.strip())
            if speakers is None:
                warnings.append(
                    f"Точка {точка.номер}: в транскрипта няма ред в [{изказване.час}] "
                    f"(изказване на {изказване.говорител})."
                )
            elif изказване.говорител not in speakers:
                warnings.append(
                    f"Точка {точка.номер}: в [{изказване.час}] говори "
                    f"{', '.join(sorted(speakers))}, а не {изказване.говорител}."
                )
    return warnings


def check_latin(протокол: Протокол, glossary: list[str] | None = None) -> list[str]:
    """Търси думи на латиница (освен термините от речника) и думи със смесени азбуки."""
    allowed = {w for term in glossary or [] for w in _LATIN_RE.findall(term)}
    warnings: list[str] = []

    def scan(where: str, text: str | None) -> None:
        if not text:
            return
        for word in _WORD_RE.findall(text):
            if not _HAS_LATIN.search(word):
                continue
            if _HAS_CYRILLIC.search(word):
                warnings.append(f"{where}: смесени кирилица и латиница „{word}“.")
            elif _LATIN_RE.fullmatch(word) and word not in allowed:
                warnings.append(f"{where}: дума на латиница „{word}“.")

    for точка in протокол.точки:
        prefix = f"Точка {точка.номер}"
        scan(f"{prefix}, заглавие", точка.заглавие)
        scan(f"{prefix}, обсъждане", точка.обсъждане)
        for k, решение in enumerate(точка.решения, start=1):
            for field in ("текст", "предложение", "отговорник", "срок"):
                scan(f"{prefix}, решение {k}, {field}", getattr(решение, field))
        for изказване in точка.изказвания:
            scan(f"{prefix}, изказване [{изказване.час}]", изказване.резюме)
    return warnings


def check_votes(протокол: Протокол) -> list[str]:
    """Гласувания, които не се връзват с присъстващите или сами със себе си.

    Гласът „против“ често се чува накъсано („…Тонев, Про. Колегата
    Стефанова…“) и моделът записва само „за“. Ако гласовете са по-малко от
    присъстващите, гласуването трябва да се провери в записа. Присъствието
    се мени по време на заседание, затова това е само сигнал за проверка.
    """
    present = len(протокол.присъстващи)
    warnings: list[str] = []
    for точка in протокол.точки:
        for k, решение in enumerate(точка.решения, start=1):
            г = решение.гласуване
            if г is None:
                continue
            where = f"Точка {точка.номер}, решение {k}"
            if г.единодушно and (г.против or г.въздържали):
                warnings.append(f"{where}: отбелязано е „единодушно“, но има гласове против или въздържали се.")
                continue
            if г.единодушно or г.за is None:
                continue
            total = г.за + (г.против or 0) + (г.въздържали or 0)
            counts = f"за {г.за}, против {г.против or 0}, въздържали се {г.въздържали or 0}"
            if present and total < present:
                warnings.append(
                    f"{where}: гласували са {total} ({counts}), а присъстват {present} — "
                    "проверете в записа дали някой не е гласувал против или се е въздържал."
                )
            elif present and total > present:
                warnings.append(f"{where}: гласовете ({counts}) са повече от присъстващите ({present}).")
    return warnings


def _seconds(час: str) -> float | None:
    """„MM:SS“ или „H:MM:SS“ -> секунди; ``None`` при друг формат."""
    try:
        parts = [int(p) for p in час.strip().split(":")]
    except ValueError:
        return None
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


def check_audio(
    протокол: Протокол,
    transcript: Transcript,
    min_conf: float = 0.5,
    max_share: float = 0.04,
    glossary: list[str] | None = None,
) -> list[str]:
    """Изказвания, при които разпознаването е било несигурно — за преслушване.

    За всяко изказване се гледат думите от неговия час до следващото
    изказване в точката. Сигнал са думите с увереност под ``min_conf`` (ако са
    поне ``max_share`` от думите) и имената, сменени автоматично от KenLM
    (главна буква преди и след смяната, не в началото на изречение) — KenLM
    понякога сменя едно име с друго („Мичев“ → „Минчев“). Смени към име от
    речника и към обикновени думи („Коги“ → „Колеги“) не се показват.
    Всяка дума е с точния си час, за да се пусне записът оттам.
    """
    known = {w for term in glossary or [] for w in term.split()}
    # Думи, които се срещат и с малка буква, са обикновени думи, не имена.
    common = {w.word.strip(".,?!").lower() for w in transcript.words if w.word[:1].islower()}
    warnings: list[str] = []
    for точка in протокол.точки:
        starts = [_seconds(i.час) for i in точка.изказвания]
        for k, изказване in enumerate(точка.изказвания):
            start = starts[k]
            if start is None:
                continue
            later = [s for s in starts[k + 1 :] if s is not None and s > start]
            end = min(later) if later else float("inf")
            words = [w for w in transcript.words if start <= w.start < end]
            if not words:
                continue
            unsure = [w for w in words if w.conf is not None and w.conf < min_conf]
            fixed = [
                w for w in words
                if w.orig and w.orig[:1].isupper() and w.orig.strip(".,?!") != w.word.strip(".,?!")
                and w.word.strip(".,?!") not in known
                and w.word.strip(".,?!").lower() not in common
            ]
            reasons: list[str] = []
            if unsure and len(unsure) / len(words) >= max_share:
                sample = ", ".join(f"[{format_timestamp(w.start)}] „{w.word}“" for w in unsure[:5])
                reasons.append(f"{len(unsure)} несигурно разпознати думи ({sample})")
            # Главна буква не в началото на изречение — име или термин.
            names = [
                w for w in fixed
                if w.word[:1].isupper() and (i := words.index(w)) > 0
                and not words[i - 1].word.endswith((".", "?", "!", "|"))
            ]
            if names:
                sample = ", ".join(f"[{format_timestamp(w.start)}] „{w.orig}“ → „{w.word}“" for w in names[:5])
                reasons.append(f"автоматично поправени имена ({sample})")
            if reasons:
                warnings.append(
                    f"Точка {точка.номер}: преслушайте [{изказване.час}] {изказване.говорител} — "
                    + "; ".join(reasons) + "."
                )
    return warnings


def check_protocol(
    протокол: Протокол,
    transcript: Transcript,
    speaker_names: dict[str, str] | None = None,
    glossary: list[str] | None = None,
) -> list[str]:
    """Всички проверки заедно."""
    return (
        check_statements(протокол, transcript, speaker_names)
        + check_latin(протокол, glossary)
        + check_votes(протокол)
        + check_audio(протокол, transcript, glossary=glossary)
    )
