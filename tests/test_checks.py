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
