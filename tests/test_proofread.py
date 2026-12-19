"""Тестове за езиковата корекция — без мрежа, с клиент-заглушка."""

import json

import pytest

from sekretar.llm import LlmClient
from sekretar.proofread import changed_fields, format_review, proofread, same_word, word_changes
from sekretar.schema import Гласуване, Протокол, Решение

ПРОТОКОЛ = Протокол.model_validate(
    {
        "орган": "Съвет",
        "дата": "2023-07-19",
        "присъстващи": ["Жана Кисьова"],
        "отсъстващи": [],
        "точки": [
            {
                "номер": 1,
                "заглавие": "Закон",
                "обсъждане": "Обсъдиха чл. 42 и срока 04.08.2023 г.",
                "изказвания": [
                    {"час": "00:17", "говорител": "Жана Кисьова", "резюме": "Popита дали работната groupe е готова."},
                    {"час": "04:40", "говорител": "Жана Кисьова", "резюме": "Предлага две забрани по чл. 42."},
                    {"час": "07:11", "говорител": "Жана Кисьова", "резюме": "Докладва становището на Жана Кисьова."},
                ],
            }
        ],
    }
)


class _Stub(LlmClient):
    """Връща фиксирани поправки и съмнения; записва какво е получил моделът."""

    def __init__(self, fixes: dict[str, str], doubts: dict[str, str] | None = None) -> None:
        self.fixes = fixes
        self.doubts = doubts or {}
        self.user = ""

    def chat(self, system: str, user: str) -> str:
        self.user = user
        texts = json.loads(user)["текстове"]
        return json.dumps(
            {
                "текстове": [
                    {"id": t["id"], "текст": self.fixes.get(t["id"], t["текст"]), "съмнение": self.doubts.get(t["id"])}
                    for t in texts
                ]
            },
            ensure_ascii=False,
        )


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("Предлага", "Предложи", True),
        ("Посочва", "Посочи", True),
        ("прави", "направи", True),
        ("Излага", "Изложи", True),
        ("Popита", "Попита", True),
        ("Докладва", "Доложи", False),
        ("смята", "счита", False),
        ("органиизирането", "организирането", True),
        ("забрани", "ограничения", False),
        ("42", "41", False),
    ],
)
def test_same_word(a: str, b: str, expected: bool) -> None:
    assert same_word(a, b) is expected


def test_word_changes() -> None:
    assert word_changes("Заявява съгласие становището.", "Заяви съгласие със становището.") == []
    assert word_changes("Прави анализ на текста.", "Анализира текста.") == ["„Прави анализ на“ → „Анализира“"]
    # Счупени думи с латиница (от реален изход на Qwen) могат да станат и две думи.
    assert word_changes("предложение на работнатаgroupта.", "предложение на работната група.") == []
    assert word_changes("Тя е_posочвала това.", "Тя е посочвала това.") == []
    # …но не и ако в поправката още има латиница.
    assert word_changes("за neposредствено след", "за неposредствено след") != []


def test_proofread_приема_езикови_поправки() -> None:
    client = _Stub(
        {
            "т1.изказване1": "Попита дали работната група е готова.",
            "т1.изказване2": "Предложи две забрани по чл. 42.",
        }
    )
    result, review = proofread(client, ПРОТОКОЛ)
    assert result.точки[0].изказвания[0].резюме == "Попита дали работната група е готова."
    assert result.точки[0].изказвания[1].резюме == "Предложи две забрани по чл. 42."
    assert [(r.id, r.вид, r.час) for r in review] == [
        ("т1.изказване1", "поправка", "00:17"),
        ("т1.изказване2", "поправка", "04:40"),
    ]
    # Час и говорител не се изпращат на модела и не се променят.
    assert "00:17" not in client.user and "говорител" not in client.user
    assert changed_fields(ПРОТОКОЛ, result) == 2
    assert ПРОТОКОЛ.точки[0].изказвания[0].резюме.startswith("Popита")


def test_proofread_отхвърля_замяна_на_думи_числа_и_имена() -> None:
    client = _Stub(
        {
            "т1.обсъждане": "Обсъдиха чл. 41 и срока 04.08.2023 г.",
            "т1.изказване2": "Предложи две ограничения по чл. 42.",
            "т1.изказване3": "Доложи становището на Жана Кисьова.",
        }
    )
    result, review = proofread(client, ПРОТОКОЛ, glossary=["Жана Кисьова"])
    assert result == ПРОТОКОЛ
    assert [(r.id, r.вид, r.причина) for r in review] == [
        ("т1.обсъждане", "отхвърлена", "променени числа"),
        ("т1.изказване2", "отхвърлена", "заменени думи: „забрани“ → „ограничения“"),
        ("т1.изказване3", "отхвърлена", "заменени думи: „Докладва“ → „Доложи“"),
    ]
    assert review[2].след == "Доложи становището на Жана Кисьова."


def test_proofread_съмнение_се_показва() -> None:
    client = _Stub({}, {"т1.изказване3": "„Докладва“ може би трябва да е „докладва за“"})
    result, review = proofread(client, ПРОТОКОЛ)
    assert result == ПРОТОКОЛ
    assert [(r.вид, r.час, r.говорител) for r in review] == [("съмнение", "07:11", "Жана Кисьова")]
    text = format_review(review)
    assert "СЪМНЕНИЕ НА КОРЕКТОРА — [07:11] Жана Кисьова" in text
    assert "причина: „Докладва“ може би" in text


def test_proofread_липсващ_текст_остава() -> None:
    class _Missing(LlmClient):
        def chat(self, system: str, user: str) -> str:
            return json.dumps({"текстове": [{"id": "т1.обсъждане", "текст": "Обсъдиха чл. 42 и срока 04.08.2023 г."}]})

    result, review = proofread(_Missing(), ПРОТОКОЛ)
    assert result == ПРОТОКОЛ
    assert [r.вид for r in review] == ["липсва", "липсва", "липсва"]


def test_proofread_коригира_текста_на_решенията() -> None:
    протокол = ПРОТОКОЛ.model_copy(deep=True)
    протокол.точки[0].решения = [Решение(текст="Заверява 328 отчетa.", гласуване=Гласуване(единодушно=True))]
    result, review = proofread(_Stub({"т1.решение1": "Заверява 328 отчета."}), протокол)
    assert result.точки[0].решения[0].текст == "Заверява 328 отчета."
    assert result.точки[0].решения[0].гласуване == Гласуване(единодушно=True)
    assert [r.id for r in review] == ["т1.решение1"]
