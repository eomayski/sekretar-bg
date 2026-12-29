"""Тестове за числата в протокола спрямо чутото в записа."""

import pytest

import re

from sekretar.checks import check_numbers
from sekretar.numbers import normalize_numbers
from sekretar.schema import Протокол
from sekretar.spoken import mark_unsure, spoken_numbers
from sekretar.transcript import parse_timestamp, Transcript, Turn, Word


def _words(text: str, start: float = 0.0) -> list[Word]:
    return [Word(word=w, start=start + i * 0.5, end=start + i * 0.5 + 0.4) for i, w in enumerate(text.split())]


@pytest.mark.parametrize(("text", "number"), [
    ("десет хиляди девет стотин деведесет и пет", "10995"),
    ("двайсет и пет сто осемдесет и четири", "25184"),
    ("четиринайсет осем сто петдесет и две", "14852"),
    ("шейсет седем девет шест", "6796"),
    ("десет осемдесет и седем", "1087"),
    ("десет осемдесет и седем", "10087"),
    ("две хиляди петстотин и едно", "2501"),
    ("два милиона триста хиляди", "2300000"),
    ("хиляда двеста четирсет и едно", "1241"),
    ("четри трийсет", "430"),
    ("трийсет и първи", "31"),
    ("седемдневен", "7"),
    ("дело 685", "685"),
])
def test_прочити(text: str, number: str) -> None:
    assert any(number in s.readings for s in spoken_numbers(_words(text)))


def test_част_от_число_не_е_прочит() -> None:
    [spoken] = spoken_numbers(_words("шест стотин трийсет и девет"))
    assert spoken.readings == {"639"}


def test_двусмислен_номер() -> None:
    [spoken] = spoken_numbers(_words("седем сто четиринайсет"))
    assert spoken.alternatives("7114") == {"714"}
    [spoken] = spoken_numbers(_words("двайсет и пет сто осемдесет и четири"))
    assert spoken.alternatives("25184") == set()
    assert spoken.alternatives("999") is None


def _check(said: str, решение: str = "", резюме: str = "Докладва.") -> list[str]:
    протокол = Протокол.model_validate({
        "орган": "Съвет", "дата": "2026-12-16", "присъстващи": [], "отсъстващи": [],
        "точки": [{
            "номер": 1, "заглавие": "Помещения на „Тодор Александров“ 137", "обсъждане": "Обсъдено.",
            "изказвания": [{"час": "00:00", "говорител": "А", "резюме": резюме}],
            "решения": [{"текст": решение}] if решение else [],
        }],
    })
    return check_numbers(протокол, Transcript(words=_words(said), turns=[]))


def test_верни_числа() -> None:
    assert _check(
        "дело десет хиляди девет стотин деведесет и пет от двайсет и пета година "
        "възнаграждение шест стотин трийсет и девет цяло и единайсет евро до десет хиляди лева",
        "По гр. дело № 10995/2025 г. – 639,11 евро, до 10 000 лева, за „Тодор Александров“ 137, от 2026 г.",
    ) == []


def test_сгрешено_число_показва_чутото() -> None:
    assert _check("дело трийсет хиляди сто трийсет и две", "По дело № 30123.") == [
        "Точка 1, решение 1: числото „30123“ в „По дело № 30123.“ не се чува в записа — "
        "чува се [00:00] „трийсет хиляди сто трийсет и две“."
    ]
    assert _check("петдесет евро", резюме="Цена 82 евро.") == [
        "Точка 1, изказване [00:00]: числото „82“, около [00:00] „Цена 82 евро.“, не се чува в записа."
    ]


def test_сгрешено_число_в_дълго_изказване_сочи_мястото() -> None:
    """Изказването започва в 00:00, а числото е чак към края му."""
    filler = " ".join(f"дума{chr(1072 + i % 30)}{chr(1072 + i // 30)}" for i in range(300))
    said = f"{filler} срокът за отговор е петдесет дни от днес"
    words = _words(said)
    at = next(w.start for w in words if w.word == "петдесет")
    [warning] = _check(said, резюме=f"{filler} срокът за отговор е 82 дни от днес.")
    seconds = parse_timestamp(re.search(r"около \[([\d:]+)\]", warning)[1])
    assert at > 60 and abs(seconds - at) <= 2
    assert "„…срокът за отговор е 82 дни от днес.“" in warning


def test_двусмислен_номер_на_дело() -> None:
    [warning] = _check("дело седем сто четиринайсет", "По търговско дело № 7114/2026 г.")
    assert warning.startswith("Точка 1: номерът на дело „7114“ може да е и 714 — чува се [00:00]")
    assert "„7114“ може да е и 714" in _check("дело седем сто четиринайсет", "Дело № 7 114/2026 г.")[0]
    # Казан и ясно — няма какво да се сверява.
    assert _check("дело седем сто четиринайсет . дело седем хиляди сто и четиринайсет", "Дело № 7114.") == []


def test_гласовете_и_записи_без_числа() -> None:
    assert _check("пет", резюме="Прието с 9 гласа „за“, 0 против и 4 въздържали се.") == []
    assert _check("Колеги, откривам.", резюме="Цена 82 евро.") == []


def test_несигурна_дума_не_потвърждава_номер() -> None:
    # Истински случай: KenLM сменя „хи“ с „хиляди“ и 1087 става 10087.
    words = _words("дело десет осемдесет и седем . дело десет хиляди осемдесет и седем")
    words[8] = words[8].model_copy(update={"conf": 0.489, "orig": "хи"})
    протокол = Протокол.model_validate({
        "орган": "Съвет", "дата": "2026-12-16", "присъстващи": [], "отсъстващи": [],
        "точки": [{"номер": 1, "заглавие": "Дела", "обсъждане": "По дело № 10087.",
                   "изказвания": [{"час": "00:00", "говорител": "А", "резюме": "Докладва."}]}],
    })
    [warning] = check_numbers(протокол, Transcript(words=words, turns=[]))
    assert "„10087“ може да е и 1087" in warning


def _marked(text: str, orig: dict[int, str]) -> str:
    words = [w.model_copy(update={"orig": orig[i]}) if i in orig else w for i, w in enumerate(_words(text))]
    transcript = Transcript(words=words, turns=[Turn(speaker="А", start=0, end=9, text=text)])
    marked = mark_unsure(transcript)
    assert transcript.turns[0].text == text  # оригиналът е непроменен
    return normalize_numbers(marked.turns[0].text)


def test_дописана_дума_се_маха_ако_числото_е_казано_и_без_нея() -> None:
    assert _marked("дело десет осемдесет и седем от Ихтиман, дело десет хиляди осемдесет и седем от", {9: "хи"}) == (
        "дело 10 87 от Ихтиман, дело 10 87 от"
    )


def test_дописана_дума_без_потвърждение_е_неясна() -> None:
    assert _marked("дело трийсет и две хиляди и шейсет от СРС", {4: "хи"}) == "дело 32060 [неясно] от СРС"
    assert _marked("двайсет и шест сто и шейсет", {3: ""}).endswith("[неясно]")


def test_правописна_поправка_не_е_неясна() -> None:
    assert _marked("трийсет хиляди сто лева", {0: "Трийсетляди", 1: "Трийсетляди"}) == "30100 лева"
    assert _marked("шест стотин лева", {0: "ше"}) == "600 лева"


def test_неподредени_думи_остават() -> None:
    transcript = Transcript(words=_words("десет хиляди"), turns=[Turn(speaker="А", start=0, end=1, text="друго")])
    assert mark_unsure(transcript) is transcript
