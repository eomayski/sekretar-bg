"""Стенографски протокол: пряка реч, редактирана изказване по изказване.

Така изглеждат официалните протоколи на САС и ВАдвС. За разлика от
:mod:`sekretar.draft` моделът не обобщава. Работи се на две стъпки:

1. **Редакция** (без мислене): транскриптът се дели на откъси от ~1200 знака,
   моделът връща всеки откъс под същия номер — с пунктуация, цифри и без
   запъвания. Часът и говорителят не минават през него. Откъс, който се върне
   подозрително къс, дълъг или липсва, се иска пак отделно; ако пак не става,
   остава разпознатият текст и секретарят получава предупреждение.
2. **Структура** (с мислене): къде започва всяка точка от дневния ред и какви
   решения са приети. Ако тя не успее, редактираният текст пак се запазва.

Изказванията са в ``Изказване.резюме`` — полето носи пълния текст, а
``Протокол.вид`` казва какво е. Добавени и изпуснати думи се търсят от
:func:`sekretar.checks.check_wording`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from pydantic import BaseModel, ConfigDict, ValidationInfo, model_validator
from pydantic.json_schema import SkipJsonSchema

from sekretar.llm import LlmClient, LlmError
from sekretar.heard import keep_dates, strip_notes
from sekretar.numbers import normalize_numbers
from sekretar.schema import СТЕНОГРАФСКИ, Изказване, Протокол, Решение, Точка, номерирай_добавените
from sekretar.spoken import mark_unsure
from sekretar.style import official, words_of
from sekretar.transcript import Transcript, Turn, format_timestamp

_PIECE_CHARS = 1200
_CHUNK_CHARS = 5000
_STRUCTURE_CHARS = 36_000
_CONTEXT_CHARS = 300
# Нормално се губят запъвания и повторения (15–25 % при спор).
_MIN_KEPT, _MAX_KEPT = 0.5, 1.35
_MIN_WORDS = 12

EDIT_PROMPT = """Ти си стенограф-редактор. Получаваш автоматично разпознат запис на заседание, разделен на номерирани откъси. Направи от тях стенографски протокол на български: пряка реч, в първо лице, почти дословно.

Разрешено е САМО:
- пунктуация и главни букви;
- числа с цифри и обичайни съкращения при закони („чл. 36, ал. 4, т. 2“);
- махане на повторения, запъвания и паразитни думи („ъъ“, „нали“, „така“ без смисъл);
- поправка на явно сгрешена при разпознаването дума или окончание, когато контекстът или речникът не оставя съмнение.

Забранено е:
- да преразказваш, съкращаваш или обобщаваш;
- да пропускаш мисъл, довод, въпрос или реплика;
- да добавяш думи, които не са казани, дори изречението да изглежда непълно;
- да променяш числа и имена. Име се поправя само към изписването му в речника.

Ако нещо е неразбираемо, остави го както е и сложи след него [неясно]. Бележка [неясно] в текста се запазва.
„[или: Тетилови]“ след дума е другото, което е чуто на това място: остави изписването, което е истинско име. „[по букви: CCBE]“ значи, че предишните срички са съкращение, казано по букви: напиши само съкращението. Не го заменяй с друго име от речника. Самите бележки не преписвай.

Изходът е само откъсите, в същия ред. Всеки започва на нов ред с номера си: „#12 текст“. Не пиши говорителя. Всеки номер трябва да присъства точно веднъж; не прехвърляй текст между номерата. Ако в откъса има само звуци без смисъл, напиши „#12 -“."""

STRUCTURE_PROMPT = """Получаваш дневния ред и стенографския запис на заседание (или част от него). Всеки ред започва с номер на откъс. Направи две неща.

1. „начала“: откъсите, в които започва обсъждането на точка от дневния ред — „точка“ е номерът от дневния ред, „откъс“ е номерът на откъса. Меродавно е обявяването от председателя („преминаваме към точка втора“). Споменаване на друга точка не е начало. Номерът, който председателят казва, може да се разминава с дневния ред — води се по темата. Ако в тази част не започва точка, списъкът е празен.
   Дневният ред може да е непълен или да липсва. Ако председателят ясно премине към въпрос, който не е в него („следващата точка касае…“), добави точка: „точка“ е първият свободен номер след вече известните, а „заглавие“ е кратко заглавие с думите от записа. „заглавие“ е null само за точка, която е изброена в „ДНЕВЕН РЕД“ или в „ТОЧКИ, ДОБАВЕНИ ДОСЕГА“. Всяка друга точка се пише със „заглавие“, дори председателят да я е обявил само с номер. Ако дневен ред не е зададен, това са всички точки, които още не са добавени. „основание“ са думите, с които председателят преминава към точката, преписани дословно от записа (най-много 20 думи); ако такива не се чуват, е null. Не е нова точка: смяна на темата вътре в обсъждането; отделно заявление, преписка, оферта или друг въпрос от същата точка; откриването, проверката на кворума и почивките.
   Точка и подточка: точка с общо име („Правни въпроси“, „Финансово-организационни въпроси“, „Текущи въпроси“) обхваща много отделни доклади, искания, становища и законопроекти. Те са подточки, а не нови точки, дори да са обявени със „следващият въпрос“ или „следващата точка“. Такава точка трае, докато председателят каже, че е изчерпана, или обяви точка със следващия номер или с друга обща тема.
   Връщане: „продължаваме с останалата част от точка втора“ (често след почивка) е начало на вече известната точка — със стария ѝ номер и „заглавие“ null. То показва и че въпросите преди него са били подточки на същата точка.
2. „решения“: по един елемент за всяко решение, прието от органа с гласуване или с изрично общо съгласие, в реда на приемане. „откъс“ е откъсът, в който решението се гласува: където председателят кани да се гласува, а ако покана не се чува — където се обявява резултатът или общото съгласие. Не е откъсът, в който предложението е направено или обсъждано. Предложение, което не е гласувано, не е решение. Ако няма решения, списъкът е празен.

За решенията:
- „точка“ е номерът на точката, която се обсъжда, когато решението се гласува.
- „текст“ казва какво е решено, по възможност с думите на предложението, с конкретните суми, срокове и номера от записа. Не измисляй номер на решението.
- „гласуване“: „за“, „против“ и „въздържали“ само с бройки, казани в записа. При „единодушно“ или без възражения „единодушно“ е true, „против“ и „въздържали“ са 0, а „за“ е null, ако бройката не е казана. Ако не е ясно как е гласувано, „гласуване“ е null.
- „предложение“ (кой какво е предложил), „отговорник“ и „срок“ са null, ако не са казани.
- Ако нещо не личи от записа, пиши „не е ясно от записа“. Не измисляй."""


class _Начало(BaseModel):
    model_config = ConfigDict(extra="forbid")

    точка: int
    откъс: int
    заглавие: str | None = None
    основание: str | None = None


class _Решение(Решение):
    точка: int
    откъс: int
    час: SkipJsonSchema[str | None] = None  # идва от откъса


class _Структура(BaseModel):
    model_config = ConfigDict(extra="forbid")

    начала: list[_Начало]
    решения: list[_Решение]

    @model_validator(mode="after")
    def _съществуват(self, info: ValidationInfo) -> _Структура:
        context = info.context or {}
        for item in [*self.начала, *self.решения]:
            if "откъси" in context and item.откъс not in context["откъси"]:
                raise ValueError(f"няма откъс {item.откъс} в тази част")
        if "точки" not in context:
            return self
        # Известните точки: зададените (без заглавие тук) и добавените в предишните части.
        известни: dict[int, str | None] = dict(context["точки"])
        for н in self.начала:
            заглавие = (н.заглавие or "").strip()
            if н.точка not in известни:
                if н.точка < 1 or not заглавие:
                    raise ValueError(f"точка {н.точка} не е в дневния ред — за нова точка трябва „заглавие“")
                известни[н.точка] = заглавие
            elif заглавие and известни[н.точка] and заглавие.casefold() != известни[н.точка].casefold():
                raise ValueError(
                    f"номер {н.точка} вече е на точката „{известни[н.точка]}“ — за същата точка „заглавие“ е null, "
                    "а новата точка получава следващия свободен номер")
        for р in self.решения:
            if р.точка not in известни:
                raise ValueError(f"няма точка {р.точка} — нито в дневния ред, нито в „начала“")
        return self


def split_turns(transcript: Transcript, max_chars: int = _PIECE_CHARS) -> Transcript:
    """Дели дългите изказвания на откъси по край на изречение, всеки със свой час."""
    words = transcript.words
    aligned = [w.word for w in words] == [t for turn in transcript.turns for t in turn.text.split()]
    pieces: list[Turn] = []
    offset = 0
    for turn in transcript.turns:
        tokens = turn.text.split()

        def time_of(i: int) -> float:
            if i == 0:
                return turn.start
            if aligned:
                return words[offset + i].start
            return turn.start + (turn.end - turn.start) * i / len(tokens)

        first = size = 0
        for i, token in enumerate(tokens):
            size += len(token) + 1
            last = i == len(tokens) - 1
            full = size >= max_chars or (size >= max_chars * 0.6 and token.endswith((".", "?", "!")))
            if last or full:
                pieces.append(Turn(speaker=turn.speaker, start=time_of(first),
                                   end=turn.end if last else time_of(i + 1),
                                   text=" ".join(tokens[first : i + 1])))
                first, size = i + 1, 0
        offset += len(tokens)
    return transcript.model_copy(update={"turns": pieces})


def _chunks(ids: list[int], sizes: dict[int, int], limit: int) -> list[list[int]]:
    result: list[list[int]] = []
    total = 0
    for i in ids:
        if not result or total + sizes[i] > limit:
            result.append([])
            total = 0
        result[-1].append(i)
        total += sizes[i]
    return result


def _parse(answer: str) -> dict[int, str]:
    found = re.finditer(r"(?ms)^\s*#(\d+)[:.]?[ \t]*(.*?)(?=^\s*#\d+|\Z)", answer)
    return {int(m[1]): m[2].strip() for m in found}


def _word_count(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _plausible(raw: str, edited: str | None) -> bool:
    """Дали откъсът е върнат цял. Кратките реплики може и да отпаднат (само звуци)."""
    if edited is None:
        return False
    before, after = _word_count(raw), _word_count(edited)
    if before < _MIN_WORDS:
        return after <= before + 4
    return _MIN_KEPT * before <= after <= _MAX_KEPT * before


@contextmanager
def _without_thinking(client: LlmClient) -> Iterator[None]:
    """Редакцията не иска мислене — с него 6 часа реч биха отнели цяла нощ."""
    if getattr(client, "external", False):
        # При част от външните модели мисленето не се изключва — само се намалява.
        before, client.effort = client.effort, "low"
        try:
            yield
        finally:
            client.effort = before
        return
    extra = getattr(client, "extra_body", None)
    if extra is None:
        yield
        return
    rest = {k: v for k, v in extra.items() if k != "reasoning_effort"}
    client.extra_body = {**rest, "chat_template_kwargs": {"enable_thinking": False}}
    try:
        yield
    finally:
        client.extra_body = extra


НЕ_Е_ОБСЪЖДАНА = "Не е обсъждана в записа."
БЕЗ_ДНЕВЕН_РЕД = "Не е зададен — определи точките от записа и дай „заглавие“ на всяка."


def _header(agenda: list[str], glossary: list[str] | None) -> str:
    text = "ДНЕВЕН РЕД:\n" + ("\n".join(f"{i}. {т}" for i, т in enumerate(agenda, start=1)) or БЕЗ_ДНЕВЕН_РЕД)
    if glossary:
        text += "\n\nРЕЧНИК (имена и термини):\n" + "\n".join(f"- {t}" for t in glossary)
    return text


def _edit(client: LlmClient, header: str, pieces: list[Turn], raw: dict[int, str], ids: list[int],
          before: str) -> dict[int, str]:
    user = header
    if before:
        user += f"\n\nПРЕДИ ТОВА (само за връзка, не го връщай):\n…{before[-_CONTEXT_CHARS:]}"
    user += "\n\nОТКЪСИ:\n" + "\n".join(f"#{i} [{pieces[i].speaker}] {raw[i]}" for i in ids)
    answer = _parse(client.chat(EDIT_PROMPT, user))
    result: dict[int, str] = {}
    for i in ids:
        if i in answer:
            # Понякога моделът преписва и говорителя: „[Иван Петров] …“, „Иван Петров: …“.
            name = re.escape(pieces[i].speaker)
            text = re.sub(rf"^(?:\[{name}\]:?|{name}:)\s*", "", answer[i])
            result[i] = "" if text in ("-", "–", "—") else text
    return result


def raw_pieces(transcript: Transcript, glossary: list[str] | None = None) -> tuple[list[Turn], dict[int, str]]:
    """Откъсите и разпознатият им текст; музика и шум (точки без думи) нямат текст."""
    pieces = mark_unsure(split_turns(transcript), glossary).turns
    return pieces, {i: normalize_numbers(p.text.strip()) for i, p in enumerate(pieces) if re.search(r"\w", p.text)}


@dataclass
class Structure:
    """Къде започват точките и какви решения са приети — по номера на откъси."""

    starts: dict[int, int] = field(default_factory=dict)  # откъс → точка
    добавени: dict[int, str] = field(default_factory=dict)
    quotes: dict[int, str] = field(default_factory=dict)  # точка → с какви думи е обявена
    decisions: list[_Решение] = field(default_factory=list)
    lost: list[list[int]] = field(default_factory=list)  # части без валиден отговор
    # Обявени като точка, но после председателят се връща към предишната: (откъс, заглавие, точка).
    подточки: list[tuple[int, str, int]] = field(default_factory=list)

    def open_at(self, ids: list[int], agenda: list[str]) -> dict[int, int]:
        """Коя точка тече във всеки откъс. Откриването е към първата точка."""
        point = 1 if agenda or not self.starts else self.starts[min(self.starts)]
        result = {}
        for i in ids:
            point = result[i] = self.starts.get(i, point)
        return result


def _fold_subpoints(found: Structure) -> None:
    """Добавена точка между две части на друга точка е нейна подточка.

    „Продължаваме с останалата част от точка втора“ идва след почивката, понякога в
    друга част на записа — моделът вече е обявил въпроса преди нея за отделна точка.
    Точките от зададения дневен ред не се пипат: те може и да са разместени.
    """
    order = [found.starts[i] for i in sorted(found.starts)]
    for n in list(found.добавени):
        places = [k for k, point in enumerate(order) if point == n]
        if not places:
            continue
        before = set(order[: places[0]]) - {n}
        around = [p for p in order[places[-1] + 1 :] if p in before]
        if not around:
            continue
        home = around[0]
        start = min(i for i, point in found.starts.items() if point == n)
        found.подточки.append((start, found.добавени.pop(n), home))
        found.quotes.pop(n, None)
        found.starts = {i: home if point == n else point for i, point in found.starts.items()}
        order = [home if point == n else point for point in order]
        for р in found.decisions:
            if р.точка == n:
                р.точка = home


def subpoint(номер: int, at: float, заглавие: str) -> str:
    return (f"Точка {номер}: [{format_timestamp(at)}] „{заглавие}“ е обявено като следваща точка, но после "
            f"председателят се връща към точка {номер} — оставено е в нея. Ако е отделна точка, отделете я.")


def _said(quote: str, text: str) -> bool:
    """Дали цитатът наистина е в текста — моделът може да смени отделна дума."""
    a, b = (re.findall(r"\w+", t.casefold()) for t in (quote, text))
    same = sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return bool(a) and same >= 0.8 * len(a)


def without_quote(номер: int, at: float) -> str:
    return (f"Точка {номер}: [{format_timestamp(at)}] моделът започва нова точка, но в "
            "записа не личи председателят да преминава към нея — проверете дали не е част от предишната.")


def structure_parts(texts: dict[int, str]) -> list[list[int]]:
    return _chunks(list(texts), {i: len(t) + 40 for i, t in texts.items()}, _STRUCTURE_CHARS)


def find_structure(client: LlmClient, pieces: list[Turn], texts: dict[int, str], agenda: list[str], орган: str,
                   дата: str, glossary: list[str] | None, next_part: Callable[[], None]) -> Structure:
    """Пита модела за точките и решенията, на части по ~36 000 знака."""
    result = Structure()
    kept = list(texts)
    lines = {i: f"#{i} [{format_timestamp(pieces[i].start)}] {pieces[i].speaker}: {texts[i]}" for i in kept}
    header = _header(agenda, glossary)
    current = 1 if agenda else None
    for chunk in structure_parts(texts):
        next_part()
        user = f"ОРГАН: {орган}\nДАТА: {дата}\n\n{header}\n\n"
        if result.добавени:
            user += "ТОЧКИ, ДОБАВЕНИ ДОСЕГА:\n" + "\n".join(f"{n}. {т}" for n, т in result.добавени.items()) + "\n\n"
        if chunk[0] != kept[0] and current is not None:
            title = result.добавени.get(current) or agenda[current - 1]
            user += f"Това е продължение на записа. Преди него се обсъждаше точка {current} („{title}“).\n\n"
        user += "ЗАПИС:\n" + "\n".join(lines[i] for i in chunk)
        известни = {**dict.fromkeys(range(1, len(agenda) + 1)), **result.добавени}
        try:
            found = client.complete_json(STRUCTURE_PROMPT, user, _Структура,
                                         context={"откъси": set(chunk), "точки": известни})
        except LlmError:
            result.lost.append(chunk)
            continue
        for item in sorted(found.начала, key=lambda н: н.откъс):
            result.starts[item.откъс] = current = item.точка
            if item.точка > len(agenda):
                result.добавени.setdefault(item.точка, (item.заглавие or "").strip())
            near = " ".join(texts.get(i, "") for i in range(item.откъс - 1, item.откъс + 2))
            if item.основание and _said(item.основание, near):
                result.quotes.setdefault(item.точка, item.основание.strip())
        result.decisions += found.решения
    _fold_subpoints(result)
    return result


def draft_verbatim(
    client: LlmClient,
    transcript: Transcript,
    agenda: list[str],
    орган: str,
    дата: str,
    glossary: list[str] | None = None,
    присъстващи: list[str] | None = None,
    отсъстващи: list[str] | None = None,
    on_part: Callable[[int, int], None] | None = None,
) -> tuple[Протокол, list[str]]:
    """Стенографски протокол и предупрежденията от самото съставяне.

    Дневният ред е подсказка: може да е непълен или празен и тогава моделът
    добавя точките, които председателят обявява.
    """
    pieces, raw = raw_pieces(transcript, glossary)
    if not raw:
        raise ValueError("Транскриптът не съдържа изказвания — не може да се състави протокол.")
    ids = list(raw)
    chunks = _chunks(ids, {i: len(raw[i]) for i in ids}, _CHUNK_CHARS)
    # Приблизително: редактираният текст е малко по-къс от разпознатия.
    total = len(chunks) + len(_chunks(ids, {i: len(raw[i]) + 40 for i in ids}, _STRUCTURE_CHARS))
    step = 0

    def next_part() -> None:
        nonlocal step
        step += 1
        if on_part is not None:
            on_part(step, max(step, total))

    header = _header(agenda, glossary)
    texts: dict[int, str] = {}
    unedited: list[int] = []
    with _without_thinking(client):
        for chunk in chunks:
            next_part()
            previous = texts.get(chunk[0] - 1, "")
            edited = _edit(client, header, pieces, raw, chunk, previous)
            for i in chunk:
                if not _plausible(raw[i], edited.get(i)):
                    edited.update(_edit(client, header, pieces, raw, [i], texts.get(i - 1, "")))
                if _plausible(raw[i], edited.get(i)):
                    texts[i] = edited[i]
                else:
                    texts[i] = raw[i]
                    unedited.append(i)

    for i in ids:
        texts[i] = official(keep_dates(raw[i], strip_notes(texts[i])), words_of(pieces[i].text))
    kept = [i for i in ids if texts[i]]
    found = find_structure(client, pieces, {i: texts[i] for i in kept}, agenda, орган, дата, glossary, next_part)
    starts, добавени, unknown = found.starts, found.добавени, bool(found.lost)
    warnings = [
        f"Между [{format_timestamp(pieces[part[0]].start)}] и [{format_timestamp(pieces[part[-1]].end)}] "
        "точките от дневния ред и решенията не са определени — попълнете ги ръчно."
        for part in found.lost
    ]
    if not agenda and not добавени:
        добавени[1] = "Заседание"  # преходи не са намерени — секретарят дели на ръка
    first = {точка: откъс for откъс, точка in sorted(starts.items(), reverse=True)}
    titles = {**dict(enumerate(agenda, start=1)),
              **dict(sorted(добавени.items(), key=lambda item: first.get(item[0], 0)))}
    точки = {n: Точка(номер=n, заглавие=т, обсъждане="", основание=found.quotes.get(n) if n in добавени else None)
             for n, т in titles.items()}
    open_at = found.open_at(kept, agenda)
    point, last = open_at[kept[0]], None
    raw_left: list[tuple[Точка, Turn]] = []
    for i in kept:
        changed = i in starts and starts[i] != point
        point = open_at[i]
        piece, statements = pieces[i], точки[point].изказвания
        if last == piece.speaker and not changed:
            statements[-1].резюме += "\n" + texts[i]
        else:
            statements.append(Изказване(час=format_timestamp(piece.start), говорител=piece.speaker, резюме=texts[i]))
        last = piece.speaker
        if i in unedited:
            raw_left.append((точки[point], piece))
    moved: list[tuple[Точка, Точка, _Решение]] = []
    for р in found.decisions:
        # Моделът понякога отнася решението към друга точка, а не към тази, която по
        # неговите собствени „начала“ тече тогава. В откъс, в който започва точка,
        # решението може да е и по предишната — там важи изборът на модела.
        начало = max((s for s in starts if s <= р.откъс), default=-1)
        known = (начало >= 0 or bool(agenda)) and not any(начало < part[-1] < р.откъс for part in found.lost)
        точка = точки[open_at[р.откъс]] if known and р.откъс not in starts else точки[р.точка]
        if точка is not точки[р.точка]:
            moved.append((точка, точки[р.точка], р))
        точка.решения.append(Решение(
            текст=official(р.текст), предложение=р.предложение and official(р.предложение), гласуване=р.гласуване,
            отговорник=р.отговорник, срок=р.срок, час=format_timestamp(pieces[р.откъс].start)))
    номерирай_добавените(list(точки.values()), len(agenda))
    for точка in точки.values():
        if not unknown and not точка.изказвания and not точка.решения:
            точка.обсъждане = НЕ_Е_ОБСЪЖДАНА
    for n in добавени:
        # Записът често почва направо с първата точка — тогава няма какво да се обяви.
        if n in first and first[n] != kept[0] and not found.quotes.get(n):
            warnings.append(without_quote(точки[n].номер, pieces[first[n]].start))
    warnings += [subpoint(точки[n].номер, pieces[i].start, title) for i, title, n in found.подточки]
    for точка, other, р in moved:
        warnings.append(
            f"Точка {точка.номер}: решението, гласувано около [{format_timestamp(pieces[р.откъс].start)}], моделът "
            f"отнесе към точка {other.номер}, но тогава се обсъжда точка {точка.номер} — проверете."
        )
    for точка, piece in raw_left:
        warnings.append(
            f"Точка {точка.номер}: [{format_timestamp(piece.start)}] {piece.speaker} — моделът не редактира "
            "този откъс и е оставен разпознатият текст."
        )
    if присъстващи is None:
        присъстващи = []
    протокол = Протокол(вид=СТЕНОГРАФСКИ, орган=орган, дата=дата, присъстващи=list(присъстващи),
                        отсъстващи=list(отсъстващи or []), точки=list(точки.values()))
    return протокол, warnings
