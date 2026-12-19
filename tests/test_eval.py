"""Тестове за eval харнеса — без мрежа, с клиент-заглушка."""

import json
from pathlib import Path

from sekretar.eval import (
    Факт,
    fact_covered,
    find_forbidden,
    load_case,
    main,
    report,
    run_once,
    score_protocol,
)
from sekretar.llm import LlmClient
from sekretar.schema import Гласуване, Протокол, Решение, Точка

FIXTURES = Path(__file__).parent / "fixtures"

ТОЧКА = Точка.model_validate(
    {
        "номер": 1,
        "заглавие": "Бюджет",
        "обсъждане": "Обсъдиха корекцията на бюджета за 2026 г.",
        "изказвания": [
            {"час": "00:00", "говорител": "Иван Петров", "резюме": "Откри заседанието."},
            {"час": "00:20", "говорител": "Росица Георгиева", "резюме": "Предложи корекция с 200 000 лв."},
        ],
    }
)


def test_fact_covered_групи_синоними() -> None:
    assert fact_covered(Факт(име="сума", търси=[["200 000", "200000"], ["лв", "лева"]]), ТОЧКА)
    assert not fact_covered(Факт(име="срок", търси=[["31.12"]]), ТОЧКА)


def test_fact_covered_по_говорител() -> None:
    fact = Факт(име="корекция", търси=[["корекция"]], говорител="Росица Георгиева")
    assert fact_covered(fact, ТОЧКА)
    # Фактът е в обсъждането, но не и в изказванията на Иван Петров.
    assert not fact_covered(fact.model_copy(update={"говорител": "Иван Петров"}), ТОЧКА)


def _case(tmp_path: Path) -> Path:
    (tmp_path / "speakers.json").write_text(
        (FIXTURES / "mock_meeting_speakers.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    case = {
        "име": "проба",
        "транскрипт": str((FIXTURES / "mock_meeting.json").resolve()),
        "говорители": "speakers.json",
        "дневен_ред": ["Бюджет"],
        "орган": "Общински съвет",
        "дата": "2026-03-31",
        "присъстващи": ["Иван Петров"],
        "очаквания": [
            {
                "номер": 1,
                "решения": 1,
                "гласувания": [{"против": 1}, {"единодушно": True}],
                "забранени": ["единодушно"],
                "факти": [
                    {"име": "корекция", "търси": [["корекция"]]},
                    {"име": "срок", "търси": [["31.12"]]},
                    {"име": "Петров откри", "търси": [["откри"]], "говорител": "Иван Петров"},
                ],
            }
        ],
    }
    path = tmp_path / "case.json"
    path.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    return path


def _protocol(решение: str | None) -> Протокол:
    решения = [] if решение is None else [
        Решение(текст=решение, гласуване=Гласуване(за=10, против=1, въздържали=0))
    ]
    return Протокол(
        орган="Общински съвет",
        дата="2026-03-31",
        присъстващи=[],
        отсъстващи=[],
        точки=[ТОЧКА.model_copy(update={"решения": решения})],
    )


def test_score_protocol(tmp_path: Path) -> None:
    loaded = load_case(_case(tmp_path))
    result = score_protocol(_protocol("Корекцията е приета единодушно."), loaded)
    assert result["пълнота"] == 0.5
    assert result["приписване"] == 1.0
    assert result["брой_решения"] == "1/1"
    assert result["разлика_решения"] == 0
    # {"против": 1} е изпълнено, {"единодушно": True} — не.
    assert result["гласувания"] == 0.5
    assert result["забранени"] == ["единодушно"]
    assert result["пропуснати"] == ["срок"]
    assert result["изказвания"] == 2


class _Stub(LlmClient):
    def __init__(self, answers: list[str]) -> None:
        self.answers = answers

    def chat(self, system: str, user: str) -> str:
        return self.answers.pop(0)


def test_run_once_брои_заявките_до_валиден_json(tmp_path: Path) -> None:
    loaded = load_case(_case(tmp_path))
    протокол, row = run_once(_Stub(["не е json", _protocol(None).model_dump_json()]), loaded)
    assert протокол is not None
    assert row["валиден"] and row["заявки"] == 2
    assert row["брой_решения"] == "0/1" and row["разлика_решения"] == 1
    assert row["гласувания"] == 0.0
    # Присъствието идва от случая, не от модела.
    assert протокол.присъстващи == ["Иван Петров"]


def test_run_once_невалиден_отговор(tmp_path: Path) -> None:
    loaded = load_case(_case(tmp_path))
    протокол, row = run_once(_Stub(["x", "y", "z"]), loaded)
    assert протокол is None
    assert row["валиден"] is False and row["заявки"] == 3


def test_report_и_score_команда(tmp_path: Path, capsys) -> None:
    draft = tmp_path / "draft.json"
    draft.write_text(_protocol(None).model_dump_json(), encoding="utf-8")
    results = tmp_path / "results.jsonl"
    case = _case(tmp_path)
    assert main(["--results", str(results), "score", str(case), str(draft), "--label", "а"]) == 0
    assert main(["--results", str(results), "score", str(case), str(draft), "--label", "а"]) == 0
    capsys.readouterr()
    assert main(["--results", str(results), "report"]) == 0
    table = capsys.readouterr().out
    assert "| проба | а | 2 | 2 | 0.50 ±0.00 | 1.00 ±0.00 | 0/1 | 1.00 ±0.00 | 0.00 ±0.00 |" in table


def test_report_празен() -> None:
    assert report([]).count("\n") == 1


def test_find_forbidden_пропуска_отрицание() -> None:
    assert find_forbidden(["гласуваха"], "текстовете не се гласуваха.") == []
    assert find_forbidden(["гласуваха"], "колегите гласуваха „за“.") == ["гласуваха"]
    assert find_forbidden(["прие решение"], "съветът не прие решение, но после прие решение.") == ["прие решение"]


def test_rescore_обновява_оценките(tmp_path: Path) -> None:
    draft = tmp_path / "draft.json"
    draft.write_text(_protocol(None).model_dump_json(), encoding="utf-8")
    results = tmp_path / "results.jsonl"
    row = {"случай": "проба", "етикет": "а", "секунди": 5, "заявки": 1, "валиден": True,
           "чернова": str(draft), "пълнота": 0.0}
    results.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    assert main(["--results", str(results), "rescore", str(_case(tmp_path))]) == 0
    updated = json.loads(results.read_text(encoding="utf-8"))
    assert updated["пълнота"] == 0.5 and updated["секунди"] == 5
