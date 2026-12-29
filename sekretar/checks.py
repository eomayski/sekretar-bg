"""Автоматични проверки на черновата преди преглед от секретаря.

Проверките не поправят нищо — само връщат предупреждения, които редакторът
показва до съответното поле. Повторно пускане на LLM заради тях е скъпо
(локалният модел работи 10–20 минути), затова решението е на човека.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from sekretar.proofread import same_word
from sekretar.schema import СТЕНОГРАФСКИ, Гласуване, Протокол, Точка
from sekretar.spoken import Spoken, is_number_word, spoken_numbers
from sekretar.style import SPOKEN, restyle
from sekretar.transcript import Transcript, format_timestamp, parse_timestamp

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
            if speakers is None and протокол.вид == СТЕНОГРАФСКИ:
                # При нова точка изказването започва по средата на реда.
                at = parse_timestamp(изказване.час)
                speakers = {
                    names.get(t.speaker, t.speaker) for t in transcript.turns
                    if at is not None and t.text.strip() and int(t.start) <= at <= t.end
                } or None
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


def _named_votes(where: str, г: Гласуване, присъстващи: list[str]) -> list[str]:
    """Поименното гласуване срещу бройките и присъстващите."""
    assert г.поименно is not None
    warnings: list[str] = []
    groups = {"за": г.поименно.за, "против": г.поименно.против, "въздържали се": г.поименно.въздържали}
    everyone = [name for names in groups.values() for name in names]
    counts = {"за": г.за, "против": г.против, "въздържали се": г.въздържали}
    for label, names in groups.items():
        if counts[label] is not None and counts[label] != len(names):
            warnings.append(f"{where}: „{label}“ са {counts[label]}, а поименно са отбелязани {len(names)}.")
    if twice := sorted({n for n in everyone if everyone.count(n) > 1}):
        warnings.append(f"{where}: отбелязани са с повече от един глас: {', '.join(twice)}.")
    if absent := [n for n in dict.fromkeys(everyone) if n not in присъстващи]:
        warnings.append(f"{where}: гласували са хора, които не са сред присъстващите: {', '.join(absent)}.")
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
    numbers: dict[str, int] = {}
    for точка in протокол.точки:
        for k, решение in enumerate(точка.решения, start=1):
            г = решение.гласуване
            where = f"Точка {точка.номер}, решение {k}"
            if решение.номер:
                numbers[решение.номер.strip()] = numbers.get(решение.номер.strip(), 0) + 1
                if numbers[решение.номер.strip()] == 2:
                    warnings.append(f"{where}: номер {решение.номер} вече е използван.")
            if г is None:
                continue
            if г.поименно:
                warnings += _named_votes(where, г, протокол.присъстващи)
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
        starts = [parse_timestamp(i.час) for i in точка.изказвания]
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


# „10 000“ е едно число; „10995/2025“, „639,11“ и „4.30“ се проверяват на части.
_NUMBER_RE = re.compile(r"(?<!\d)\d{1,3}(?:[ \u00a0]\d{3})+(?!\d)|\d+")
# Гласовете често се броят по имена, не се казват като число (вж. check_votes).
_VOTES_RE = re.compile(r"\b\d+ (?:глас\w*|„?за\b“?|„?против\b“?|„?въздържал\w*“?)")
_CASE_RE = re.compile(r"(?:№|\bдел[оа]\w*)\s*(\d{1,3}(?:[ \u00a0]\d{3})+(?!\d)|\d{3,})")
# Моделът отнася казаното и към съседните изказвания.
_BEFORE_S, _AFTER_S = 60, 180


def _numbers(text: str) -> list[str]:
    """Числата в текста като низове от цифри, без повторения и водещи нули."""
    text = _VOTES_RE.sub(" ", text)
    found = (re.sub(r"\D", "", n).lstrip("0") or "0" for n in _NUMBER_RE.findall(text))
    return list(dict.fromkeys(found))


def _quotes(text: str, number: str) -> list[tuple[int, str]]:
    """Къде в текста е числото: колко думи има преди него и думите наоколо."""
    result = []
    for m in _NUMBER_RE.finditer(_VOTES_RE.sub(lambda v: " " * len(v[0]), text)):
        if (re.sub(r"\D", "", m[0]).lstrip("0") or "0") == number:
            before, after = text[: m.start()].split(), text[m.start() :].split()
            quote = " ".join(before[-4:] + after[:5])
            result.append((len(re.findall(r"\w+", text[: m.start()])),
                           f"„{'…' if len(before) > 4 else ''}{quote}{'…' if len(after) > 5 else ''}“"))
    return result


def _moments(text: str, places: list[int], said: list[tuple[str, float]]) -> list[float]:
    """Кога е казана думата с такъв номер в текста — по най-близката дума, която е и в разпознатото.

    Изказване в стенографски протокол може да е дълго час и началото му не помага. При
    числа, за които се знае кога са казани, 106 от 109 излизат на до 10 секунди (ВАдвС).
    """
    words = [w[:5] for w in re.findall(r"\w+", text.lower())]
    blocks = SequenceMatcher(None, [w for w, _ in said], words, autojunk=False).get_matching_blocks()[:-1]
    result = []
    for place in places if blocks else []:
        near = min(blocks, key=lambda b: max(b.b - place, place - (b.b + b.size - 1), 0))
        result.append(said[near.a + min(max(place - near.b, 0), near.size - 1)][1])
    return result


def _close(a: str, b: str) -> bool:
    """Една сменена, пропусната или добавена цифра, или две разменени."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        differ = [i for i in range(len(a)) if a[i] != b[i]]
        return len(differ) == 1 or (len(differ) == 2 and a[differ[0]] == b[differ[1]] and a[differ[1]] == b[differ[0]])
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1 :] == short for i in range(len(long)))


def check_numbers(
    протокол: Протокол, transcript: Transcript, glossary: list[str] | None = None
) -> list[str]:
    """Числа в протокола (дела, суми, дати, срокове), които не се чуват в записа.

    Числата в изказване се търсят около часа му, тези в обсъждането и
    решенията — в целия откъс на точката. Приема се всеки възможен прочит на
    казаното, затова предупреждение има само когато никой не съвпада. Година
    може да е казана съкратено („двайсет и шеста“) или да е тази на заседанието.
    Номер на дело, който навсякъде е чут двусмислено („седем сто четиринайсет“ —
    714 или 7114) или несигурно, се отбелязва веднъж за точката — сверява се с преписката.
    Гласуванията се проверяват от :func:`check_votes`.

    Предупреждението сочи мястото с думите около числото и приблизителния му час.
    """
    spoken = spoken_numbers(transcript.words)
    if not spoken:
        return []
    known = {n for text in [протокол.дата, *(glossary or []), *(т.заглавие for т in протокол.точки)] for n in _numbers(text)}
    starts = sorted({s for т in протокол.точки for i in т.изказвания if (s := parse_timestamp(i.час)) is not None})
    warnings: list[str] = []

    def unclear(точка: Точка, heard: list[Spoken]) -> None:
        texts = [r.текст for r in точка.решения] + [i.резюме for i in точка.изказвания] + [точка.обсъждане]
        for number in dict.fromkeys(n for text in texts for c in _CASE_RE.findall(text) for n in _numbers(c)):
            found = [(s, other) for s in heard if (other := s.alternatives(number)) is not None]
            if found and all(other or s.unsure for s, other in found):
                others = sorted(set().union(*(other for _, other in found)), key=len)
                places = ", ".join(f"[{format_timestamp(s.start)}] „{s.text}“" for s, _ in found[:3])
                doubt = f"може да е и {' или '.join(others[:2])}" if others else "е чут несигурно"
                warnings.append(
                    f"Точка {точка.номер}: номерът на дело „{number}“ {doubt} — "
                    f"чува се {places}. Сверете го с преписката."
                )

    said = [(t[:5], w.start) for w in sorted(transcript.words, key=lambda w: w.start)
            for t in re.findall(r"\w+", w.word.lower())]

    def scan(where: str, text: str | None, heard: list[Spoken],
             span: tuple[float, float] | None = None, час: str | None = None) -> None:
        readings = set().union(*(s.readings for s in heard)) if heard else set()
        for number in _numbers(text or ""):
            year = number[2:].lstrip("0") if re.fullmatch(r"20\d\d", number) else None
            if number in known or number in readings or (year and year in readings):
                continue
            quotes = _quotes(text or "", number)[:3]
            times = [parse_timestamp(час)] * len(quotes) if час else []
            if span:
                times = _moments(text or "", [at for at, _ in quotes], [w for w in said if span[0] <= w[1] < span[1]])
            located = [t for t in times if t is not None]
            if len(located) == len(quotes):
                places = [f"[{format_timestamp(t)}] {quote}" for t, (_, quote) in zip(located, quotes)]
                message = f"{where}: числото „{number}“, около {', '.join(places)}, не се чува в записа"
            else:
                message = f"{where}: числото „{number}“ в {', '.join(q for _, q in quotes)} не се чува в записа"
            similar = [s for s in heard if len(number) >= 3 and any(_close(number, r) for r in s.readings)]
            if similar:
                if located:
                    similar.sort(key=lambda s: min(abs(s.start - t) for t in located))
                message += " — чува се " + ", ".join(f"[{format_timestamp(s.start)}] „{s.text}“" for s in similar[:3])
            warnings.append(message + ".")

    for точка in протокол.точки:
        spans: list[tuple[float, float]] = []
        for изказване in точка.изказвания:
            start = parse_timestamp(изказване.час)
            if start is None:
                continue
            end = next((s for s in starts if s > start), float("inf"))
            spans.append((start - _BEFORE_S, end + _AFTER_S))
            scan(f"Точка {точка.номер}, изказване [{изказване.час}]", изказване.резюме,
                 [s for s in spoken if spans[-1][0] <= s.start < spans[-1][1]], span=(start, end))
        heard = [s for s in spoken if any(a <= s.start < b for a, b in spans)] if spans else spoken
        scan(f"Точка {точка.номер}, обсъждане", точка.обсъждане, heard)
        for k, решение in enumerate(точка.решения, start=1):
            scan(f"Точка {точка.номер}, решение {k}",
                 " | ".join(filter(None, (решение.текст, решение.предложение, решение.срок))), heard, час=решение.час)
        unclear(точка, heard)
    return warnings


# „член 36, алинея 4“ и „чл. 36, ал. 4“ са едно и също.
_ABBREVIATED = {"член", "членове", "алинея", "алинеи", "точка", "точки", "параграф", "адвокат", "номер", "процента"}
_MIN_ADDED = 4  # по-кратките думи са служебни
_MIN_OMITTED = 6
_NEAR = 25


def _content(words: list[str]) -> list[str]:
    return [
        w for w in words
        if len(w) >= _MIN_ADDED and w.isalpha() and w not in _ABBREVIATED and w != "стотин" and not is_number_word(w)
    ]


def _respelled(heard: list[str], written: list[str]) -> bool:
    """„ивагурова“ → „Ива Згурова“, „който“ → „когото“: поправен правопис, не нова дума."""
    return SequenceMatcher(None, "".join(heard), "".join(written), autojunk=False).ratio() >= 0.6


def check_wording(
    протокол: Протокол, transcript: Transcript, machine: Протокол | None = None
) -> list[str]:
    """Думи в стенографски протокол, които ги няма в разпознатото, и изпуснати пасажи.

    Моделът понякога дописва („влизането на наредбата“ → „влизането в сила на
    наредбата“). Форми на същата дума и казаното до ~25 думи наоколо не се
    броят, числата са за :func:`check_numbers`. С ``machine`` се гледат само
    изказванията, които секретарят не е променял — неговите редакции не са грешка.
    """
    if протокол.вид != СТЕНОГРАФСКИ or not transcript.words:
        return []
    # Оправеното само по оформление пак е текст на модела.
    untouched = machine and {
        (и.час, и.резюме) for p in (machine, restyle(machine, transcript)) for т in p.точки for и in т.изказвания}
    starts = sorted({s for т in протокол.точки for и in т.изказвания if (s := parse_timestamp(и.час)) is not None})
    heard = sorted(transcript.words, key=lambda w: w.start)
    warnings: list[str] = []
    for точка in протокол.точки:
        for изказване in точка.изказвания:
            start = parse_timestamp(изказване.час)
            if start is None or (untouched is not None and (изказване.час, изказване.резюме) not in untouched):
                continue
            end = next((s for s in starts if s > start), float("inf"))
            said = [(t, w.start) for w in heard if start <= w.start < end for t in re.findall(r"\w+", w.word.lower())]
            raw = [SPOKEN.get(t, t) for t, _ in said]
            text = [SPOKEN.get(t, t) for t in re.findall(r"\w+", изказване.резюме.lower())]
            added: list[str] = []
            omitted: list[str] = []
            for op, a, b, c, d in SequenceMatcher(None, raw, text, autojunk=False).get_opcodes():
                if op in ("insert", "replace"):
                    near = raw[max(0, a - _NEAR) : b + _NEAR]
                    new = [w for w in _content(text[c:d]) if w != "неясно" and not any(same_word(r, w) for r in near)]
                    if new and not _respelled(raw[a:b], text[c:d]):
                        at = said[min(a, len(said) - 1)][1] if said else start
                        added.append(f"[{format_timestamp(at)}] „{' '.join(new)}“"
                                     + (f" (чуто: „{' '.join(raw[a:b])}“)" if b > a else ""))
                if op in ("delete", "replace"):
                    near = text[max(0, c - _NEAR) : d + _NEAR]
                    lost = [w for w in _content(raw[a:b]) if not any(same_word(w, r) for r in near)]
                    if len(lost) >= _MIN_OMITTED:
                        omitted.append(f"[{format_timestamp(said[a][1])}] „{' '.join(raw[a:b][:15])}…“")
            where = f"Точка {точка.номер}, изказване [{изказване.час}] {изказване.говорител}"
            if added:
                warnings.append(f"{where}: думи, които не са разпознати в записа — " + ", ".join(added) + ".")
            if omitted:
                warnings.append(f"{where}: изпуснат текст — " + ", ".join(omitted) + ".")
    return warnings


def check_protocol(
    протокол: Протокол,
    transcript: Transcript,
    speaker_names: dict[str, str] | None = None,
    glossary: list[str] | None = None,
    machine: Протокол | None = None,
) -> list[str]:
    """Всички проверки заедно. ``machine`` — последната версия от модел, вж. :func:`check_wording`."""
    return (
        check_statements(протокол, transcript, speaker_names)
        + check_latin(протокол, glossary)
        + check_votes(протокол)
        + check_wording(протокол, transcript, machine)
        + check_numbers(протокол, transcript, glossary)
        + check_audio(протокол, transcript, glossary=glossary)
    )
