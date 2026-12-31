"""Съставяне на чернова на протокол от транскрипт (стъпка 5 от pipeline-а).

Вход: транскрипт с изказвания + дневен ред (+ речник, имена на говорителите
и присъствие от проверката на кворума).
Изход: обект :class:`~sekretar.schema.Протокол`, който секретарят проверява
и одобрява ръчно.

Дълги заседания (транскрипт над ``SEKRETAR_DRAFT_MAX_CHARS`` знака) се правят
на части по време: всяка част дава точките с казаното в нея, после частите се
сливат в код — изказванията и решенията подред, обобщенията едно след друго.
С мисленето една чернова иска ~0,55 токена изход на знак от транскрипта, така
че 94 000 знака (2 ч 10 мин) не се побират в контекста от 65 536 токена.

Присъствието не се извлича от записа: той често започва след проверката на
кворума и споменава хора, които не са присъствали. Затова „присъстващи“ и
„отсъстващи“ се вземат от входа (или от имената на говорителите), а не от LLM.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Callable
from pathlib import Path

from sekretar.checks import check_protocol
from sekretar.glossary import load_glossary
from sekretar.heard import strip_notes
from sekretar.llm import LlmClient, LlmError, client_from_env
from sekretar.numbers import normalize_numbers
from sekretar.schema import РЕЗЮМЕ, Протокол, Точка, номерирай_добавените
from sekretar.spoken import mark_unsure
from sekretar.transcript import Transcript, format_timestamp, format_transcript, load_transcript, parse_timestamp

# Точки 5–7 (46 000 знака) минаха наведнъж: ~18 000 токена вход + ~26 000 изход.
MAX_CHARS_DEFAULT = 48_000
# Част: около 3/4 от лимита, за да има място, ако моделът мисли повече.
_PART_FILL = 0.75
# Границата между частите се търси в ±15% от целта — при най-дългата пауза.
_BOUNDARY_WINDOW = 0.15

НЕ_Е_ОБСЪЖДАНО_В_ЧАСТТА = "Не е обсъждано в тази част."

SYSTEM_PROMPT: str = """Ти си опитен секретар на колективен орган (общински съвет, управителен съвет, комисия). По автоматичен транскрипт на заседание съставяш ЧЕРНОВА на протокол, която след това се проверява и одобрява от човек.

Правила:
1. Записвай само това, което е казано или прието на заседанието според транскрипта. Не добавяй факти, имена, суми, срокове или решения, които ги няма в транскрипта.
2. Ако нещо е недочуто, неясно или противоречиво, пиши „не е ясно от записа“. Не гадай.
3. Всяко решение и всеки резултат от гласуване трябва да съответства на конкретно изказване в транскрипта.
4. Следвай дневния ред: по една точка за всеки пункт от дневния ред, със същия номер и заглавие. Ако по някоя точка не е обсъждано нищо, отбележи това в „обсъждане“. Всичко, обсъдено и решено от обявяването на една точка до обявяването на следващата, принадлежи на тази точка — дори въпросът да не е изброен в подточките ѝ (например покупка, обсъдена по време на „Финансово-организационни въпроси“). Дневният ред може да е непълен или да липсва. Ако председателят ясно премине към въпрос, който не е в него („следващата точка касае…“), добави точка с първия свободен номер след известните и с кратко заглавие по думите от записа. Не е нова точка: смяна на темата вътре в обсъждането; отделно заявление, преписка, оферта или друг въпрос от същата точка; откриването, проверката на кворума и почивките.
5. Ако в едно решение няма предложение, гласуване, отговорник или срок, остави съответното поле null. Не пиши „не е ясно от записа“ за неща, които просто не е имало.
6. „присъстващи“ и „отсъстващи“ копирай от секцията ПРИСЪСТВИЕ на входа. Ако я няма, остави ги празни списъци.
7. Числата, сумите, датите и резултатите от гласуване пиши с цифри — в транскрипта те са изписани с думи (например „двеста хиляди“ → „200 000“, „двайсет и седма година“ → „2027 г.“). Номерата на дела пиши без интервал („№ 25184/2026 г.“).
8. Транскриптът е автоматичен и може да съдържа грешно разпознати думи. Имената и термините изписвай така, както са в речника и дневния ред, когато е ясно кой или какво е имано предвид. „[неясно]“ след число значи, че част от него е предположена, а не чута: напиши числото с цифри и „(не е ясно от записа)“ до него. „[или: …]“ след дума е другото, което е чуто на това място: избери изписването, което е истинско име. „[по букви: CCBE]“ значи, че предишните срички са съкращение, казано по букви — напиши само съкращението. Самите бележки не преписвай.
9. „обсъждане“ е обобщение на точката в 2–4 изречения. „изказвания“ са подробностите: по едно за всяко съществено изказване, в реда на транскрипта. „час“ е точно часът в квадратните скоби в началото на реда от транскрипта, „говорител“ е точно името от същия ред — ако там е етикет на неразпознат глас (например „SPEAKER_08“), пиши етикета без промяна, а не „не е ясно от записа“; секретарят ще го смени с име. „резюме“ е 1–2 изречения за казаното. Ако изказване продължава на няколко поредни реда, ползвай часа на първия. Поздрави, благодарности и кратки процедурни реплики пропускай. Не приписвай на говорител думи, които не са на неговия ред.
10. „обсъждане“ и „резюме“ са неутрални, в трето лице, на книжовен български език, в минало свършено време: „предложи“, „подкрепи“, „попита“, „възрази“. Не използвай преизказни форми без „е“ („направил“, „подкрепила“) — те внушават, че фактът е чут от другиго. Без оценки.
11. Пиши само на български език, без думи на латиница, освен ако са в речника.
12. „решения“ съдържа по един елемент за всяко решение, прието от органа — с гласуване или с изрично общо съгласие — в реда на приемане. По една точка може да има няколко решения (например по всяко заявление или искане поотделно). Ако по точката не е прието решение или тя не е обсъждана в записа, „решения“ е празен списък. Ако само е обявено какво предстои (например „ще се изготви становище“), запиши го в „обсъждане“, а не в „решения“.
13. „текст“ на решението казва какво е решено, с конкретните суми, срокове, номера на дела и брой документи от записа. Не измисляй номера на решения.
14. „гласуване“: попълни „за“, „против“ и „въздържали“ само с бройки, които са казани в записа. Ако е обявено „единодушно“ или „приема се“ без възражения, „единодушно“ е true, „против“ и „въздържали“ са 0, а „за“ е null, ако бройката не е казана. Ако някой е гласувал против или се е въздържал поименно, отрази това. Ако не е ясно как е гласувано, „гласуване“ е null.
15. Ако предложението е изменено по време на обсъждането (например с друг срок или сума) и от записа не личи коя версия е подложена на гласуване, запиши и двете версии в „обсъждане“, а в съответното поле на решението пиши „не е ясно от записа“.
16. „час“ на решението е часът в квадратните скоби на реда, в който то се гласува: където председателят кани да се гласува, а ако покана не се чува — където се обявява резултатът или общото съгласие. Не е редът, в който предложението е направено или обсъждано. Препиши часа точно; ако не личи кога е гласувано, „час“ е null."""


def build_user_prompt(
    transcript_text: str,
    agenda: list[str],
    орган: str,
    дата: str,
    glossary: list[str] | None = None,
    присъстващи: list[str] | None = None,
    отсъстващи: list[str] | None = None,
) -> str:
    """Сглобява потребителското съобщение от секции, разделени с празен ред."""
    секции: list[str] = [f"ОРГАН: {орган}", f"ДАТА: {дата}"]

    if присъстващи or отсъстващи:
        секции.append(
            "ПРИСЪСТВИЕ:\n"
            f"Присъстващи: {', '.join(присъстващи or []) or 'няма'}\n"
            f"Отсъстващи: {', '.join(отсъстващи or []) or 'няма'}"
        )

    дневен_ред = "\n".join(f"{i}. {точка}" for i, точка in enumerate(agenda, start=1))
    секции.append(f"ДНЕВЕН РЕД:\n{дневен_ред or 'Не е зададен — определи точките от транскрипта.'}")

    речник = [term.strip() for term in (glossary or []) if term.strip()]
    if речник:
        terms = "\n".join(f"- {term}" for term in речник)
        секции.append(f"РЕЧНИК (имена и термини):\n{terms}")

    секции.append(f"ТРАНСКРИПТ:\n{transcript_text}")

    return "\n\n".join(секции)


def part_prompt(
    номер: int, брой: int, part: Transcript, previous: Точка | None, добавени: dict[int, str] | None = None
) -> str:
    """Секция ЧАСТ: коя част е и коя точка е била обсъждана в края на предишната."""
    start = format_timestamp(part.turns[0].start)
    end = format_timestamp(part.turns[-1].end)
    lines = [
        f"ЧАСТ: Това е част {номер} от {брой} на заседанието — от {start} до {end}. "
        "Останалите части се обработват отделно и после се сливат.",
        "- Включи всички точки от дневния ред, но попълвай само казаното в тази част.",
        f"- За точка, която не е обсъждана в тази част, „обсъждане“ е точно „{НЕ_Е_ОБСЪЖДАНО_В_ЧАСТТА}“, "
        "а „изказвания“ и „решения“ са празни.",
    ]
    if добавени:
        lines.append(
            "- В предишните части извън дневния ред са добавени: "
            + "; ".join(f"точка {n} „{т}“" for n, т in добавени.items())
            + ". Ползвай същия номер само за същата точка; друга нова точка получава следващия свободен номер."
        )
    if previous is not None:
        lines.append(
            f"- В края на предишната част се обсъждаше точка {previous.номер} „{previous.заглавие}“. "
            "Началото на тази част принадлежи на нея, докато председателят не обяви следваща точка."
        )
    return "\n".join(lines)


def split_transcript(
    transcript: Transcript, max_chars: int, speaker_names: dict[str, str] | None = None
) -> list[Transcript]:
    """Части по време, всяка под ~3/4 от ``max_chars`` знака; реже се между изказвания."""
    sizes = [len(format_transcript(Transcript(turns=[t]), speaker_names)) + 1 for t in transcript.turns]
    total = sum(sizes)
    if total <= max_chars or len(transcript.turns) < 2:
        return [transcript]
    count = math.ceil(total / (max_chars * _PART_FILL))
    cumulative = [0]
    for size in sizes:
        cumulative.append(cumulative[-1] + size)
    turns = transcript.turns
    cuts: list[int] = []
    window = total / count * _BOUNDARY_WINDOW
    for i in range(1, count):
        target = total * i / count
        low = cuts[-1] + 1 if cuts else 1
        if low >= len(turns):
            break
        candidates = [k for k in range(low, len(turns)) if abs(cumulative[k] - target) <= window]
        if not candidates:
            candidates = [min(range(low, len(turns)), key=lambda k: abs(cumulative[k] - target))]
        cuts.append(max(candidates, key=lambda k: turns[k].start - turns[k - 1].end))
    bounds = [0, *cuts, len(turns)]
    return [Transcript(turns=turns[a:b]) for a, b in zip(bounds, bounds[1:]) if a < b]


def _не_е_обсъждано(точка: Точка) -> bool:
    return (
        not точка.изказвания
        and not точка.решения
        and точка.обсъждане.strip().lower().startswith("не е обсъждано в тази част")
    )


def last_discussed(протокол: Протокол) -> Точка | None:
    """Точката, по която в частта е говорено последно (без часове — с най-голям номер)."""
    def key(т: Точка) -> tuple[float, int]:
        return max((parse_timestamp(и.час) or 0.0 for и in т.изказвания), default=0.0), т.номер

    return max((т for т in протокол.точки if not _не_е_обсъждано(т)), key=key, default=None)


def merge_parts(parts: list[Протокол]) -> Протокол:
    """Слива частите по номер на точка: изказванията и решенията подред, обобщенията едно след друго."""
    merged = parts[0].model_copy(deep=True)
    точки: list[Точка] = []
    for номер in sorted({т.номер for p in parts for т in p.точки}):
        same = [т for p in parts for т in p.точки if т.номер == номер]
        discussed = [т for т in same if not _не_е_обсъждано(т)]
        точки.append(Точка(
            номер=номер,
            заглавие=next((т.заглавие for т in same if т.заглавие.strip()), ""),
            обсъждане="\n\n".join(т.обсъждане for т in discussed) or "Не е обсъждано.",
            изказвания=[и for т in discussed for и in т.изказвания],
            решения=[р for т in discussed for р in т.решения],
        ))
    merged.точки = точки
    return merged


def _check_vote_times(протокол: Протокол, part: Transcript) -> None:
    """Маха часа на решение, който не е начало на ред от транскрипта — моделът го е измислил."""
    lines = {int(t.start) for t in part.turns}
    for точка in протокол.точки:
        for решение in точка.решения:
            seconds = parse_timestamp((решение.час or "").strip("[] "))
            решение.час = format_timestamp(seconds) if seconds in lines else None


def draft_protocol(
    client: LlmClient,
    transcript: Transcript,
    agenda: list[str],
    орган: str,
    дата: str,
    speaker_names: dict[str, str] | None = None,
    glossary: list[str] | None = None,
    присъстващи: list[str] | None = None,
    отсъстващи: list[str] | None = None,
    max_chars: int | None = None,
    on_part: Callable[[int, int], None] | None = None,
) -> Протокол:
    """Съставя чернова на протокол чрез ``client``.

    „присъстващи“ и „отсъстващи“ в резултата са винаги тези от входа. Без
    ``присъстващи`` се ползват имената на говорителите от транскрипта.

    Дълъг транскрипт се прави на части (вж. :func:`split_transcript`);
    ``on_part(номер, брой)`` се вика преди всяка част.

    Дневният ред е подсказка: може да е непълен или празен и тогава моделът
    добавя точките, които председателят обявява.

    Хвърля ``ValueError``, ако транскриптът не съдържа нито едно изказване —
    в такъв случай няма какво да се протоколира.
    """
    if not transcript.turns:
        raise ValueError("Транскриптът не съдържа изказвания — не може да се състави протокол.")

    if присъстващи is None:
        присъстващи = speakers_in_order(transcript, speaker_names)
    if max_chars is None:
        max_chars = int(os.environ.get("SEKRETAR_DRAFT_MAX_CHARS", MAX_CHARS_DEFAULT))
    parts = split_transcript(mark_unsure(transcript, glossary), max_chars, speaker_names)
    results: list[Протокол] = []
    добавени: dict[int, str] = {}
    for номер, part in enumerate(parts, start=1):
        if on_part is not None:
            on_part(номер, len(parts))
        transcript_text = normalize_numbers(format_transcript(part, speaker_names))
        user_prompt = build_user_prompt(
            transcript_text, agenda, орган, дата, glossary, присъстващи, отсъстващи
        )
        if len(parts) > 1:
            previous = last_discussed(results[-1]) if results else None
            user_prompt += "\n\n" + part_prompt(номер, len(parts), part, previous, добавени)
        result = client.complete_json(
            SYSTEM_PROMPT, user_prompt, Протокол, context={"брой_точки": len(agenda)}
        )
        _check_vote_times(result, part)
        for точка in result.точки:
            точка.обсъждане = strip_notes(точка.обсъждане)
            for изказване in точка.изказвания:
                изказване.резюме = strip_notes(изказване.резюме)
            for решение in точка.решения:
                решение.текст = strip_notes(решение.текст)
        results.append(result)
        for точка in result.точки:
            if точка.номер > len(agenda):
                добавени.setdefault(точка.номер, точка.заглавие)
    протокол = merge_parts(results) if len(results) > 1 else results[0]
    номерирай_добавените(протокол.точки, len(agenda))
    протокол.вид = РЕЗЮМЕ
    протокол.присъстващи = list(присъстващи)
    протокол.отсъстващи = list(отсъстващи or [])
    return протокол


def speakers_in_order(
    transcript: Transcript, speaker_names: dict[str, str] | None
) -> list[str]:
    """Имената на говорителите в реда на първото им изказване.

    Етикети без име (``SPEAKER_03``) не са хора и не се включват.
    """
    names = speaker_names or {}
    result: list[str] = []
    for turn in transcript.turns:
        name = names.get(turn.speaker)
        if name and turn.text.strip() and name not in result:
            result.append(name)
    return result


def _read_lines(path: str | Path) -> list[str]:
    """Чете файл и връща непразните редове, без водещите и крайните интервали."""
    with open(path, encoding="utf-8") as file:
        return [line.strip() for line in file if line.strip()]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m sekretar.draft",
        description=(
            "Съставя чернова на протокол от транскрипт на заседание. "
            "Резултатът е JSON по схемата на протокола и се изисква последваща "
            "проверка и одобрение от човек."
        ),
    )
    parser.add_argument(
        "transcript",
        metavar="TRANSCRIPT.json",
        help="път до JSON файла с транскрипта от bgmasr",
    )
    parser.add_argument(
        "--agenda",
        required=True,
        metavar="AGENDA.txt",
        help="текстов файл с дневния ред — по един пункт на ред",
    )
    parser.add_argument(
        "--орган",
        dest="organ",
        required=True,
        metavar="ИМЕ",
        help="органът, от който е заседанието (например „Общински съвет“)",
    )
    parser.add_argument(
        "--дата",
        dest="date",
        required=True,
        metavar="ГГГГ-ММ-ДД",
        help="дата на заседанието във формат ГГГГ-ММ-ДД",
    )
    parser.add_argument(
        "--speakers",
        metavar="SPEAKERS.json",
        help="JSON обект със съответствие между етикет на говорител и реално име",
    )
    parser.add_argument(
        "--присъстващи",
        dest="present",
        metavar="PRESENT.txt",
        help="текстов файл с присъстващите по проверката на кворума — по едно име на ред",
    )
    parser.add_argument(
        "--отсъстващи",
        dest="absent",
        metavar="ABSENT.txt",
        help="текстов файл с отсъстващите — по едно име на ред",
    )
    parser.add_argument(
        "--glossary",
        metavar="GLOSSARY.txt",
        help="текстов файл с речник от имена и термини — по един на ред",
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="OUT.json",
        help="път за резултатния JSON файл (по подразбиране — стандартния изход)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Команден ред: транскрипт + дневен ред -> JSON протокол."""
    args = _build_parser().parse_args(argv)

    try:
        agenda = _read_lines(args.agenda)
        glossary = load_glossary(args.glossary).terms() if args.glossary else None
        present = _read_lines(args.present) if args.present else None
        absent = _read_lines(args.absent) if args.absent else None
        speaker_names: dict[str, str] | None = None
        if args.speakers:
            with open(args.speakers, encoding="utf-8") as file:
                speakers_data = json.load(file)
            if not isinstance(speakers_data, dict):
                raise ValueError(
                    "Файлът за говорителите трябва да е JSON обект от вида „етикет“: „реално име“."
                )
            speaker_names = {str(key): str(value) for key, value in speakers_data.items()}

        transcript = load_transcript(args.transcript)
        client = client_from_env()
        protocol = draft_protocol(
            client,
            transcript,
            agenda,
            args.organ,
            args.date,
            speaker_names=speaker_names,
            glossary=glossary,
            присъстващи=present,
            отсъстващи=absent,
        )
    except LlmError as exc:
        print(f"Грешка при съставяне на протокола: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Грешка при четене на файла: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Грешка във входните данни: {exc}", file=sys.stderr)
        return 1

    warnings = check_protocol(protocol, transcript, speaker_names, glossary)
    if warnings:
        print("За проверка от секретаря:", file=sys.stderr)
        for warning in warnings:
            print(f"  - {warning}", file=sys.stderr)

    result = protocol.model_dump_json(indent=2)
    if args.output:
        Path(args.output).write_text(result + "\n", encoding="utf-8")
    else:
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())