"""Тестове за езиковата корекция — без мрежа, с клиент-заглушка."""

import json

from sekretar.llm import LlmClient
from sekretar.proofread import changed_fields, proofread
from sekretar.schema import Протокол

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
                    {"час": "04:40", "говорител": "Жана Кисьова", "резюме": "Предложи две забрани по чл. 42."},
                    {"час": "07:11", "говорител": "Жана Кисьова", "резюме": "Цитира Жана Кисьова."},
                ],
            }
        ],
    }
)


class _Stub(LlmClient):
    """Връща фиксирани поправки; записва какво е получил моделът."""

    def __init__(self, fixes: dict[str, str]) -> None:
        self.fixes = fixes
        self.user = ""

    def chat(self, system: str, user: str) -> str:
        self.user = user
        texts = json.loads(user)["текстове"]
        return json.dumps(
            {"текстове": [{"id": t["id"], "текст": self.fixes.get(t["id"], t["текст"])} for t in texts]},
            ensure_ascii=False,
        )


def test_proofread_поправя_само_текстовете() -> None:
    client = _Stub({"т1.изказване1": "Попита дали работната група е готова."})
    result, warnings = proofread(client, ПРОТОКОЛ)
    assert warnings == []
    assert result.точки[0].изказвания[0].резюме == "Попита дали работната група е готова."
    # Час и говорител не се изпращат на модела и не се променят.
    assert "00:17" not in client.user and "говорител" not in client.user
    assert result.точки[0].изказвания[0].час == "00:17"
    assert changed_fields(ПРОТОКОЛ, result) == 1
    # Оригиналът не е променен.
    assert ПРОТОКОЛ.точки[0].изказвания[0].резюме.startswith("Popита")


def test_proofread_отхвърля_промяна_на_числа_и_имена() -> None:
    client = _Stub(
        {
            "т1.обсъждане": "Обсъдиха чл. 41 и срока 04.08.2023 г.",
            "т1.изказване3": "Цитира колегата.",
        }
    )
    result, warnings = proofread(client, ПРОТОКОЛ, glossary=["Жана Кисьова"])
    assert result.точки[0].обсъждане == ПРОТОКОЛ.точки[0].обсъждане
    assert result.точки[0].изказвания[2].резюме == "Цитира Жана Кисьова."
    assert warnings == [
        "т1.обсъждане: поправката е отхвърлена (променени числа).",
        "т1.изказване3: поправката е отхвърлена (изчезнало име/термин „Жана Кисьова“).",
    ]


def test_proofread_липсващ_текст_остава() -> None:
    class _Missing(LlmClient):
        def chat(self, system: str, user: str) -> str:
            return json.dumps({"текстове": [{"id": "т1.обсъждане", "текст": "Обсъдиха чл. 42 и срока 04.08.2023 г."}]})

    result, warnings = proofread(_Missing(), ПРОТОКОЛ)
    assert result.точки[0].изказвания[1].резюме == "Предложи две забрани по чл. 42."
    assert len(warnings) == 3
