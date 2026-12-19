"""Тестове за автоматичните проверки на черновата — без мрежа."""

from sekretar.checks import check_latin, check_protocol, check_statements
from sekretar.schema import Протокол
from sekretar.transcript import Transcript, Turn

NAMES = {"SPEAKER_00": "Стефан Марчев", "SPEAKER_01": "Жана Кисьова"}
TRANSCRIPT = Transcript(
    turns=[
        Turn(speaker="SPEAKER_00", start=5.0, end=20.0, text="Колеги, откривам."),
        Turn(speaker="SPEAKER_01", start=65.4, end=300.0, text="Докладвам по чл. 42."),
        Turn(speaker="SPEAKER_00", start=3725.0, end=3730.0, text="Благодаря."),
    ]
)


def _protocol(изказвания: list[dict], обсъждане: str = "Обсъдиха чл. 42.") -> Протокол:
    return Протокол.model_validate(
        {
            "орган": "Съвет",
            "дата": "2023-07-19",
            "присъстващи": [],
            "отсъстващи": [],
            "точки": [
                {"номер": 1, "заглавие": "Закон", "обсъждане": обсъждане, "изказвания": изказвания}
            ],
        }
    )


def test_check_statements_вярно_изказване() -> None:
    протокол = _protocol(
        [
            {"час": "01:05", "говорител": "Жана Кисьова", "резюме": "Докладва."},
            {"час": "1:02:05", "говорител": "Стефан Марчев", "резюме": "Благодари."},
        ]
    )
    assert check_statements(протокол, TRANSCRIPT, NAMES) == []


def test_check_statements_грешен_говорител_и_час() -> None:
    протокол = _protocol(
        [
            {"час": "01:05", "говорител": "Стефан Марчев", "резюме": "Докладва."},
            {"час": "02:00", "говорител": "Жана Кисьова", "резюме": "Каза нещо."},
        ]
    )
    assert check_statements(протокол, TRANSCRIPT, NAMES) == [
        "Точка 1: в [01:05] говори Жана Кисьова, а не Стефан Марчев.",
        "Точка 1: в транскрипта няма ред в [02:00] (изказване на Жана Кисьова).",
    ]


def test_check_latin_разрешава_термини_от_речника() -> None:
    протокол = _protocol(
        [{"час": "01:05", "говорител": "Жана Кисьова", "резюме": "Предложението на работната groupe."}],
        обсъждане="Обсъдиха участието в UIA и в Zoom.",
    )
    assert check_latin(протокол, ["UIA"]) == [
        "Точка 1, обсъждане: дума на латиница „Zoom“.",
        "Точка 1, изказване [01:05]: дума на латиница „groupe“.",
    ]


def test_check_protocol_събира_всички() -> None:
    протокол = _protocol([{"час": "09:99", "говорител": "X", "резюме": "groupe"}])
    assert len(check_protocol(протокол, TRANSCRIPT, NAMES)) == 2


def test_check_latin_смесени_азбуки() -> None:
    протокол = _protocol(
        [{"час": "01:05", "говорител": "Жана Кисьова", "резюме": "Popита за недовeждане до тайна, чл. 42а."}]
    )
    assert check_latin(протокол) == [
        "Точка 1, изказване [01:05]: смесени кирилица и латиница „Popита“.",
        "Точка 1, изказване [01:05]: смесени кирилица и латиница „недовeждане“.",
    ]


def test_check_audio_несигурни_думи_и_сменени_имена() -> None:
    from sekretar.checks import check_audio
    from sekretar.transcript import Word

    words = [Word(word="колеги", start=0.5, end=0.9, conf=0.99)]
    words += [Word(word="и", start=1.0 + i, end=1.5 + i, conf=0.3 if i in (5, 6) else 0.95) for i in range(20)]
    words += [
        Word(word="колегата", start=65.5, end=66.0, conf=0.99),
        Word(word="Минчев", start=66.1, end=66.5, conf=0.9, orig="Мичев"),
        Word(word="Кисьова", start=67.0, end=67.5, conf=0.9, orig="Кисел"),
        Word(word="Колеги", start=68.0, end=68.5, conf=0.9, orig="Коги"),
    ]
    transcript = Transcript(words=words, turns=TRANSCRIPT.turns)
    протокол = _protocol(
        [
            {"час": "00:05", "говорител": "Стефан Марчев", "резюме": "Откри."},
            {"час": "01:05", "говорител": "Жана Кисьова", "резюме": "Докладва."},
        ]
    )
    assert check_audio(протокол, transcript, glossary=["Жана Кисьова"]) == [
        "Точка 1: преслушайте [00:05] Стефан Марчев — 2 несигурно разпознати думи "
        "([00:06] „и“, [00:07] „и“).",
        "Точка 1: преслушайте [01:05] Жана Кисьова — автоматично поправени имена "
        "([01:06] „Мичев“ → „Минчев“).",
    ]
