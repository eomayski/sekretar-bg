"""Отрязани имена, съкращения по букви и сгрешени години."""

from sekretar.checks import check_dates
from sekretar.heard import heard_notes, keep_years, strip_notes
from sekretar.schema import Протокол
from sekretar.spoken import mark_unsure
from sekretar.transcript import Transcript, Turn, Word


def _words(text: str, orig: dict[str, str] | None = None) -> list[Word]:
    return [Word(word=w, start=i, end=i + 1, orig=(orig or {}).get(w)) for i, w in enumerate(text.split())]


def _noted(text: str, orig: dict[str, str] | None = None, glossary: list[str] | None = None) -> str:
    t = Transcript(words=_words(text, orig), turns=[Turn(speaker="А", start=0, end=99, text=text)])
    return mark_unsure(t, glossary).turns[0].text


def test_отрязано_име() -> None:
    assert _noted("договор с АПИ, Европа", {"АПИ,": "АПИС,"}, ["АПИС"]) == "договор с АПИС, Европа"
    assert _noted("Таня Градина каза", {"Градина": "Градинарова"}, ["Таня Градинарова"]) == "Таня Градинарова каза"
    # Името не е в речника — двата варианта отиват при модела.
    assert _noted("делото Тети срещу", {"Тети": "Тетилови"}) == "делото Тети [или: Тетилови] срещу"


def test_истинските_поправки_остават() -> None:
    assert heard_notes(_words("Колега да за да Се види се", {"Колега": "Колегалега", "Се": "Сега"})) == {}
    assert heard_notes(_words("Колега уважаема колега", {"Колега": "Колегалега"})) == {}
    assert heard_notes(_words("на Закона за", {"Закона": "Закон"}), ["Закон за адвокатурата"]) == {}
    assert heard_notes(_words("Христов каза", {"Христов": "Христовв"})) == {}


def test_съкращение_по_букви() -> None:
    assert _noted("сесия на си си би в Страсбург") == "сесия на си си би [по букви: CCBE] в Страсбург"
    assert _noted("на си си би и значението им") == "на си си би и [по букви: CCBE] значението им"
    assert _noted("файл в пи ди еф за") == "файл в пи ди еф [по букви: PDF] за"
    assert _noted("федерация и ю ай ей в която") == "федерация и ю ай ей [по букви: UIA] в която"
    assert _noted("оферта от ел ем ви за") == "оферта от ел ем ви [по букви: LMV] за"


def test_обикновени_думи_не_са_съкращение() -> None:
    for text in ("ще ти ви и кажа", "че не си би отишъл", "и ще си ви взема", "те ти би и"):
        assert _noted(text) == text


def test_бележките_не_остават() -> None:
    assert strip_notes("делото Тетилови [или: Тети] и CCBE [по букви: CCBE], 5 [неясно]") == "делото Тетилови и CCBE, 5 [неясно]"


def test_годината_остава_чутата() -> None:
    raw = "на тринайсти ноември 2026 година, а на 3 март 2024 и 5 март 2025"
    assert keep_years(raw, "На 13 ноември 2025 г.") == "На 13 ноември 2026 г."
    # Две години за същия месец или нечута дата — не се гадае.
    assert keep_years(raw, "на 3 март 2023, на 1 май 2020") == "на 3 март 2023, на 1 май 2020"


def _dates(said: str, решение: str) -> list[str]:
    протокол = Протокол.model_validate({
        "орган": "Съвет", "дата": "2026-11-26", "присъстващи": [], "отсъстващи": [],
        "точки": [{"номер": 1, "заглавие": "А", "обсъждане": "", "изказвания": [], "решения": [{"текст": решение}]}]})
    return check_dates(протокол, Transcript(words=_words(said), turns=[]))


def test_сгрешена_година() -> None:
    said = "публикуван на тринайсти ноември две хиляди двайсет и шеста година а отчетът за двайсет и пета"
    assert _dates(said, "Публикуван на 13 ноември 2025 г.") == [
        "Точка 1, решение 1: годината в „13 ноември 2025“ не е чутата — чува се [00:02] „тринайсти ноември две хиляди двайсет и шеста“."]
    assert len(_dates(said, "Публикуван на 13.11.2025 г.")) == 1
    assert _dates(said, "Публикуван на 13 ноември 2026 г.") == []
    assert _dates("на тринайсти ноември двайсет и шеста година", "На 13.11.2026 г.") == []
    # Годината не е казана или датата не се чува — няма с какво да се сравни.
    assert _dates("на тринайсти ноември решихме", "На 13.11.2025 г.") == []
    assert _dates("на пети май две хиляди двайсет и шеста", "На 13.11.2025 г.") == []
