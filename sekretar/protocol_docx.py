"""Протоколът като Word документ — цял или само с решенията (стъпка 9).

Оформлението следва публикуваните протоколи на Софийския адвокатски съвет: дневен ред,
присъстващи, „Гласували: …“, „На основание горното, Съветът постанови“, „Р Е Ш Е Н И Е №“.
Нищо не се измисля: липсващите данни (номер, час, брой гласове) излизат като многоточие за
попълване. Имената излизат, както са подадени: пълни за вътрешния протокол; за
публикуване инициалите ги слага преди това :mod:`sekretar.public_version`.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict

from sekretar.checks import parse_timestamp
from sekretar.schema import СТЕНОГРАФСКИ, Гласуване, Изказване, Протокол, Решение, Точка

Обхват = Literal["пълен", "решения"]

ПРАЗНО = "…………"
_ПОРЕДНИ = ("първа", "втора", "трета", "четвърта", "пета", "шеста", "седма", "осма", "девета", "десета",
            "единадесета", "дванадесета", "тринадесета", "четиринадесета", "петнадесета", "шестнадесета",
            "седемнадесета", "осемнадесета", "деветнадесета", "двадесета")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class ДанниПротокол(BaseModel):
    """Каквото го няма в записа и го въвежда секретарят. Празното излиза като многоточие."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    номер: str = ""
    заседание: Literal["редовно", "извънредно"] = "редовно"
    начало: str = ""
    край: str = ""
    председател: str = ""
    длъжност: str = "Председател"
    секретар: str = ""
    длъжност_секретар: str = "Секретар"


def _дата(iso: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso)
    return f"{m[3]}.{m[2]}.{m[1]} г." if m else iso


def _на_органа(орган: str) -> str:
    """„Софийски адвокатски съвет“ → „на Софийския адвокатски съвет“; непознатото — без членуване."""
    first, _, rest = орган.partition(" ")
    if first.endswith("ски") and rest:
        return f"на {first}я {rest}"
    if first == "Висш" and rest:
        return f"на Висшия {rest}"
    return f"на {орган}"


def _заглавие(точка: Точка) -> str:
    """Без номера отпред: в някои дневни редове той е въведен и в самото заглавие."""
    return re.sub(rf"^{точка.номер}\s*[.)]\s*", "", точка.заглавие.strip())


def _поредна(номер: int) -> str:
    return f"точка {_ПОРЕДНИ[номер - 1]}" if номер <= len(_ПОРЕДНИ) else f"точка {номер}"


def _фамилии(протокол: Протокол) -> dict[str, str]:
    """Име → фамилия, както в официалните протоколи; при еднакви фамилии остава цялото име."""
    names = {n for т in протокол.точки for р in т.решения if р.гласуване and (v := р.гласуване.поименно)
             for n in (*v.за, *v.против, *v.въздържали)} | set(протокол.присъстващи)
    last = {n: n.split()[-1] for n in names if n.split()}
    count = Counter(last.values())
    return {n: s if count[s] == 1 else n for n, s in last.items()}


def _гласували(г: Гласуване | None, фамилии: dict[str, str]) -> str:
    if г is None:
        return f"Гласували: {ПРАЗНО}"

    def part(count: int | None, names: list[str], none: str, one: str, many: str) -> str:
        if count is None and names:
            count = len(names)
        if count == 0:
            return none
        text = f"{ПРАЗНО if count is None else count} {one if count == 1 else many}"
        return text + (" – " + ", ".join(sorted(фамилии.get(n, n) for n in names)) if names else "")

    v = г.поименно
    text = "Гласували: " + ", ".join((
        part(г.за, v.за if v else [], "няма за", "за", "за"),
        part(г.против, v.против if v else [], "няма против", "против", "против"),
        part(г.въздържали, v.въздържали if v else [], "няма въздържал се", "въздържал се", "въздържали се"),
    ))
    return text + (" – единодушно" if г.единодушно else "")


def _говорител(име: str, данни: ДанниПротокол) -> str:
    unknown = re.fullmatch(r"SPEAKER_(\d+)", име)
    if unknown:
        return f"НЕРАЗПОЗНАТ ГЛАС {unknown[1]}"
    chairs = данни.председател and име == данни.председател and данни.длъжност.lower().startswith("председател")
    return ("ПРЕДСЕДАТЕЛЯТ " if chairs else "") + име.upper()


def _след_изказване(точка: Точка, решение: Решение) -> int:
    """След кое изказване е гласувано; -1 — неизвестно, решението е в края на точката."""
    voted = parse_timestamp(решение.час) if решение.час else None
    if voted is None:
        return -1
    starts = [parse_timestamp(и.час) for и in точка.изказвания]
    return max((i for i, s in enumerate(starts) if s is not None and s <= voted), default=-1)


def protocol_docx(протокол: Протокол, данни: ДанниПротокол, обхват: Обхват, одобрен: bool) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH as ALIGN
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    # Без това Word взема друг шрифт за кирилицата.
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:cs"), "Times New Roman")
    normal.paragraph_format.space_after = Pt(4)
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Cm(2.54)

    def body(text: str, *, bold: str = "", keep: bool = False, before: int = 0) -> None:
        p = document.add_paragraph()
        p.paragraph_format.space_before = Pt(before)
        p.alignment = ALIGN.JUSTIFY
        p.paragraph_format.first_line_indent = Cm(1.25)
        p.paragraph_format.keep_with_next = keep
        if bold:
            p.add_run(_CONTROL.sub("", bold)).bold = True
        p.add_run(_CONTROL.sub("", text))

    def center(text: str, *, before: int = 6) -> None:
        p = document.add_paragraph()
        p.alignment = ALIGN.CENTER
        p.paragraph_format.space_before = Pt(before)
        p.paragraph_format.keep_with_next = True
        p.add_run(_CONTROL.sub("", text)).bold = True

    def text_of(text: str, bold: str = "") -> None:
        lines = [line.strip() for line in text.split("\n") if line.strip()] or [""]
        body(lines[0], bold=bold)
        for line in lines[1:]:
            body(line)

    фамилии = _фамилии(протокол)

    def decision(р: Решение) -> None:
        proposal = р.предложение if обхват == "пълен" else None
        if proposal:
            body(proposal, bold="Предложение: ", keep=True, before=10)
        body(_гласували(р.гласуване, фамилии), keep=True, before=0 if proposal else 10)
        body("На основание горното, Съветът постанови", keep=True)
        center(f"Р Е Ш Е Н И Е № {р.номер or ПРАЗНО}")
        text_of(р.текст)
        if р.отговорник:
            body(р.отговорник, bold="Отговорник: ")
        if р.срок:
            body(р.срок, bold="Срок: ")

    def statement(и: Изказване) -> None:
        text_of(и.резюме, bold=f"{_говорител(и.говорител, данни)}: – ")

    if not одобрен:
        header = section.header.paragraphs[0]
        header.alignment = ALIGN.RIGHT
        header.add_run("ПРОЕКТ – неодобрен протокол").bold = True
    footer = section.footer.paragraphs[0]
    footer.alignment = ALIGN.CENTER
    run = footer.add_run()
    for kind, value in (("begin", ""), ("", "PAGE"), ("end", "")):
        element = OxmlElement("w:fldChar" if kind else "w:instrText")
        if kind:
            element.set(qn("w:fldCharType"), kind)
        else:
            element.text = value
        run._r.append(element)

    center("П Р О Т О К О Л", before=0)
    center(f"№ {данни.номер or ПРАЗНО}", before=0)
    body(f"На {_дата(протокол.дата)} от {данни.начало or ПРАЗНО} ч. се проведе {данни.заседание} заседание "
         f"{_на_органа(протокол.орган)} при следния")
    center("Д Н Е В Е Н   Р Е Д")
    for точка in протокол.точки:
        body(f"{точка.номер}. {_заглавие(точка)}")
    for title, names in (("Присъстват:", протокол.присъстващи), ("Отсъстват:", протокол.отсъстващи)):
        if names or title == "Присъстват:":
            body("", bold=title, keep=True)
            for i, name in enumerate(names or [ПРАЗНО], start=1):
                body(f"{i}. {name}")

    for точка in протокол.точки:
        if обхват == "решения" and not точка.решения:
            continue
        p = document.add_paragraph()
        p.paragraph_format.space_before = Pt(14)
        p.paragraph_format.keep_with_next = True
        p.paragraph_format.first_line_indent = Cm(1.25)
        p.add_run(f"По {_поредна(точка.номер)} от дневния ред:").bold = True
        if обхват == "решения":
            for р in точка.решения:
                decision(р)
            continue
        body(_заглавие(точка))
        if точка.обсъждане.strip():
            text_of(точка.обсъждане)
        # В стенографския протокол решението е след изказването, при което е гласувано.
        after = [_след_изказване(точка, р) if протокол.вид == СТЕНОГРАФСКИ else -1 for р in точка.решения]
        for i, изказване in enumerate(точка.изказвания):
            statement(изказване)
            for р, at in zip(точка.решения, after):
                if at == i:
                    decision(р)
        for р, at in zip(точка.решения, after):
            if at < 0:
                decision(р)

    body(f"Заседанието е закрито в {данни.край or ПРАЗНО} ч.", before=14)
    for name, role in ((данни.председател, данни.длъжност), (данни.секретар, данни.длъжност_секретар)):
        p = document.add_paragraph()
        p.paragraph_format.space_before = Pt(24)
        p.paragraph_format.keep_with_next = True
        p.add_run(_CONTROL.sub("", f"{name or ПРАЗНО}: ………………………"))
        document.add_paragraph(_CONTROL.sub("", f"/{role or ПРАЗНО}/"))

    out = io.BytesIO()
    document.save(out)
    return out.getvalue()
