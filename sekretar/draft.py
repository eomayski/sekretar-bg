"""Съставяне на чернова на протокол от транскрипт (стъпка 5 от pipeline-а).

Вход: транскрипт с изказвания + дневен ред (+ речник, имена на говорителите
и присъствие от проверката на кворума).
Изход: обект :class:`~sekretar.schema.Протокол`, който секретарят проверява
и одобрява ръчно.

Присъствието не се извлича от записа: той често започва след проверката на
кворума и споменава хора, които не са присъствали. Затова „присъстващи“ и
„отсъстващи“ се вземат от входа (или от имената на говорителите), а не от LLM.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sekretar.checks import check_protocol
from sekretar.glossary import load_glossary
from sekretar.llm import LlmClient, LlmError, client_from_env
from sekretar.numbers import normalize_numbers
from sekretar.schema import Протокол
from sekretar.transcript import Transcript, format_transcript, load_transcript

SYSTEM_PROMPT: str = """Ти си опитен секретар на колективен орган (общински съвет, управителен съвет, комисия). По автоматичен транскрипт на заседание съставяш ЧЕРНОВА на протокол, която след това се проверява и одобрява от човек.

Правила:
1. Записвай само това, което е казано или прието на заседанието според транскрипта. Не добавяй факти, имена, суми, срокове или решения, които ги няма в транскрипта.
2. Ако нещо е недочуто, неясно или противоречиво, пиши „не е ясно от записа“. Не гадай.
3. Всяко решение и всеки резултат от гласуване трябва да съответства на конкретно изказване в транскрипта.
4. Следвай дневния ред: по една точка за всеки пункт от дневния ред, със същия номер и заглавие. Ако по някоя точка не е обсъждано нищо, отбележи това в „обсъждане“. Всичко, обсъдено и решено от обявяването на една точка до обявяването на следващата, принадлежи на тази точка — дори въпросът да не е изброен в подточките ѝ (например покупка, обсъдена по време на „Финансово-организационни въпроси“). Нова точка след последната добавяй само ако председателят изрично обяви въпрос извън дневния ред.
5. Ако в едно решение няма предложение, гласуване, отговорник или срок, остави съответното поле null. Не пиши „не е ясно от записа“ за неща, които просто не е имало.
6. „присъстващи“ и „отсъстващи“ копирай от секцията ПРИСЪСТВИЕ на входа. Ако я няма, остави ги празни списъци.
7. Числата, сумите, датите и резултатите от гласуване пиши с цифри — в транскрипта те са изписани с думи (например „двеста хиляди“ → „200 000“, „двайсет и седма година“ → „2027 г.“).
8. Транскриптът е автоматичен и може да съдържа грешно разпознати думи. Имената и термините изписвай така, както са в речника и дневния ред, когато е ясно кой или какво е имано предвид.
9. „обсъждане“ е обобщение на точката в 2–4 изречения. „изказвания“ са подробностите: по едно за всяко съществено изказване, в реда на транскрипта. „час“ е точно часът в квадратните скоби в началото на реда от транскрипта, „говорител“ е точно името от същия ред — ако там е етикет на неразпознат глас (например „SPEAKER_08“), пиши етикета без промяна, а не „не е ясно от записа“; секретарят ще го смени с име. „резюме“ е 1–2 изречения за казаното. Ако изказване продължава на няколко поредни реда, ползвай часа на първия. Поздрави, благодарности и кратки процедурни реплики пропускай. Не приписвай на говорител думи, които не са на неговия ред.
10. „обсъждане“ и „резюме“ са неутрални, в трето лице, на книжовен български език, в минало свършено време: „предложи“, „подкрепи“, „попита“, „възрази“. Не използвай преизказни форми без „е“ („направил“, „подкрепила“) — те внушават, че фактът е чут от другиго. Без оценки.
11. Пиши само на български език, без думи на латиница, освен ако са в речника.
12. „решения“ съдържа по един елемент за всяко решение, прието от органа — с гласуване или с изрично общо съгласие — в реда на приемане. По една точка може да има няколко решения (например по всяко заявление или искане поотделно). Ако по точката не е прието решение или тя не е обсъждана в записа, „решения“ е празен списък. Ако само е обявено какво предстои (например „ще се изготви становище“), запиши го в „обсъждане“, а не в „решения“.
13. „текст“ на решението казва какво е решено, с конкретните суми, срокове, номера на дела и брой документи от записа. Не измисляй номера на решения.
14. „гласуване“: попълни „за“, „против“ и „въздържали“ само с бройки, които са казани в записа. Ако е обявено „единодушно“ или „приема се“ без възражения, „единодушно“ е true, „против“ и „въздържали“ са 0, а „за“ е null, ако бройката не е казана. Ако някой е гласувал против или се е въздържал поименно, отрази това. Ако не е ясно как е гласувано, „гласуване“ е null.
15. Ако предложението е изменено по време на обсъждането (например с друг срок или сума) и от записа не личи коя версия е подложена на гласуване, запиши и двете версии в „обсъждане“, а в съответното поле на решението пиши „не е ясно от записа“."""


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
    секции.append(f"ДНЕВЕН РЕД:\n{дневен_ред}")

    речник = [term.strip() for term in (glossary or []) if term.strip()]
    if речник:
        terms = "\n".join(f"- {term}" for term in речник)
        секции.append(f"РЕЧНИК (имена и термини):\n{terms}")

    секции.append(f"ТРАНСКРИПТ:\n{transcript_text}")

    return "\n\n".join(секции)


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
) -> Протокол:
    """Съставя чернова на протокол чрез ``client``.

    „присъстващи“ и „отсъстващи“ в резултата са винаги тези от входа. Без
    ``присъстващи`` се ползват имената на говорителите от транскрипта.

    Хвърля ``ValueError``, ако дневният ред е празен или транскриптът не съдържа
    нито едно изказване — в такъв случай няма какво да се протоколира.
    """
    if not agenda:
        raise ValueError("Дневният ред е празен — не може да се състави протокол.")
    if not transcript.turns:
        raise ValueError("Транскриптът не съдържа изказвания — не може да се състави протокол.")

    transcript_text = normalize_numbers(format_transcript(transcript, speaker_names))
    if присъстващи is None:
        присъстващи = speakers_in_order(transcript, speaker_names)
    user_prompt = build_user_prompt(
        transcript_text, agenda, орган, дата, glossary, присъстващи, отсъстващи
    )
    протокол = client.complete_json(
        SYSTEM_PROMPT, user_prompt, Протокол, context={"брой_точки": len(agenda)}
    )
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