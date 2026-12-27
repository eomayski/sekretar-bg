"""Тестове за чернова на протокол — без мрежа, чрез клиент-заглушка."""

from pathlib import Path

import pytest

from sekretar import draft as draft_module
from sekretar.draft import SYSTEM_PROMPT, build_user_prompt, draft_protocol, main
from sekretar.llm import LlmClient, LlmError
from sekretar.schema import Протокол
from sekretar.transcript import Transcript, Turn, load_transcript

FIXTURES = Path(__file__).parent / "fixtures"
AGENDA = [
    "Корекция на общинския бюджет за две хиляди двадесет и шеста година",
    "Изграждане на детска градина в квартал Младост",
    "Разни",
]


def _stub_answer() -> str:
    return Протокол(
        орган="Общински съвет",
        дата="2026-03-31",
        присъстващи=["Иван Петров", "Димитър Кръстев"],
        отсъстващи=["Георги Димитров", "Мария Станчева"],
        точки=[
            {
                "номер": 1,
                "заглавие": AGENDA[0],
                "обсъждане": "Димитър Кръстев предложи корекция на бюджета.",
                "решения": [
                    {
                        "текст": "Корекцията е приета.",
                        "предложение": "Бюджетът да бъде коригиран.",
                        "гласуване": {"за": 11, "против": 1, "въздържали": 1},
                    }
                ],
            },
            {"номер": 2, "заглавие": AGENDA[1], "обсъждане": "Не е обсъждано."},
            {"номер": 3, "заглавие": AGENDA[2], "обсъждане": "Не е обсъждано."},
        ],
    ).model_dump_json()


class _StubClient(LlmClient):
    """Клиент с фиксиран отговор; записва извикванията."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    def chat(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.answer


def _transcript() -> Transcript:
    return Transcript(
        turns=[
            Turn(speaker="SPEAKER_00", start=0.0, end=5.0, text="Откривам заседанието."),
            Turn(speaker="SPEAKER_01", start=6.0, end=11.0, text="Правя предложение."),
        ]
    )


def test_build_user_prompt_ред_и_номерация_на_секциите() -> None:
    result = build_user_prompt(
        "ТРАНСКРИПТ ТУК",
        ["Първа точка", "Втора точка"],
        "Общински съвет",
        "2026-03-31",
    )

    lines = result.splitlines()
    assert lines[0] == "ОРГАН: Общински съвет"
    assert "ДАТА: 2026-03-31" in lines
    assert "ДНЕВЕН РЕД:" in lines

    red_index = lines.index("ДНЕВЕН РЕД:")
    assert lines[red_index + 1] == "1. Първа точка"
    assert lines[red_index + 2] == "2. Втора точка"

    # Секциите са разделени с празен ред и са в зададения ред.
    assert result.index("ОРГАН:") < result.index("ДАТА:") < result.index("ДНЕВЕН РЕД:")
    assert result.index("ДНЕВЕН РЕД:") < result.index("ТРАНСКРИПТ:")
    assert "\n\nТРАНСКРИПТ:\nТРАНСКРИПТ ТУК" in result
    assert "РЕЧНИК" not in result


def test_build_user_prompt_речник_само_когато_е_зададен() -> None:
    for glossary in (None, [], ["  ", ""]):
        result = build_user_prompt("текст", ["Точка"], "Орган", "2026-01-01", glossary)
        assert "РЕЧНИК" not in result

    result = build_user_prompt(
        "текст",
        ["Точка"],
        "Орган",
        "2026-01-01",
        ["Иван Петров", "Общински съвет"],
    )
    lines = result.splitlines()
    assert "РЕЧНИК (имена и термини):" in lines
    index = lines.index("РЕЧНИК (имена и термини):")
    assert lines[index + 1] == "- Иван Петров"
    assert lines[index + 2] == "- Общински съвет"
    # Речникът е преди транскрипта и след дневния ред.
    assert lines.index("ДНЕВЕН РЕД:") < index < lines.index("ТРАНСКРИПТ:")


def test_draft_protocol_използва_system_prompt_и_реални_имена() -> None:
    client = _StubClient(_stub_answer())
    result = draft_protocol(
        client,
        _transcript(),
        AGENDA,
        "Общински съвет",
        "2026-03-31",
        speaker_names={"SPEAKER_00": "Иван Петров", "SPEAKER_01": "Димитър Кръстев"},
    )

    assert isinstance(result, Протокол)
    assert result.орган == "Общински съвет"
    assert result.точки[0].номер == 1

    system_prompt, user_prompt = client.calls[0]
    assert system_prompt.startswith(SYSTEM_PROMPT)

    assert "Иван Петров" in user_prompt
    assert "Димитър Кръстев" in user_prompt
    assert "SPEAKER_" not in user_prompt
    assert "Правя предложение." in user_prompt
    assert AGENDA[0] in user_prompt


def _точка(номер: int, заглавие: str, **fields) -> dict:
    return {"номер": номер, "заглавие": заглавие, "обсъждане": "Обсъдиха.", **fields}


def _answer(*точки: dict) -> str:
    return Протокол(орган="Съвет", дата="2026-03-31", присъстващи=[], отсъстващи=[], точки=list(точки)).model_dump_json()


def test_без_дневен_ред_точките_са_от_модела() -> None:
    client = _StubClient(_answer(_точка(1, "Бюджет"), _точка(2, "Разни")))
    протокол = draft_protocol(client, _transcript(), [], "Съвет", "2026-03-31")
    assert [(т.номер, т.заглавие, т.добавена) for т in протокол.точки] == [(1, "Бюджет", True), (2, "Разни", True)]
    assert "ДНЕВЕН РЕД:\nНе е зададен" in client.calls[0][1]
    with pytest.raises(LlmError):
        draft_protocol(_StubClient(_answer()), _transcript(), [], "Съвет", "2026-03-31")


def test_добавените_точки_получават_поредни_номера() -> None:
    client = _StubClient(_answer(_точка(1, "Правна помощ"), _точка(5, "Почистване"), _точка(7, "Етични правила")))
    протокол = draft_protocol(client, _transcript(), ["Правна помощ"], "Съвет", "2026-03-31")
    assert [(т.номер, т.добавена) for т in протокол.точки] == [(1, False), (2, True), (3, True)]


def test_следващата_част_знае_добавените_точки() -> None:
    изк = {"час": "02:00", "говорител": "Иван Петров", "резюме": "Предложи."}
    client = _PartsClient([_answer(_точка(1, "Бюджет"), _точка(2, "Хижа", изказвания=[изк])),
                           _answer(_точка(1, "Бюджет", обсъждане=draft_module.НЕ_Е_ОБСЪЖДАНО_В_ЧАСТТА), _точка(2, "Хижа"))])
    протокол = draft_protocol(client, _long_transcript(), ["Бюджет"], "Съвет", "2026-03-31", max_chars=3000)
    assert "са добавени: точка 2 „Хижа“" in client.calls[1] and "се обсъждаше точка 2 „Хижа“" in client.calls[1]
    assert [т.заглавие for т in протокол.точки] == ["Бюджет", "Хижа"]


def test_draft_protocol_хвърля_при_празен_транскрипт() -> None:
    client = _StubClient(_stub_answer())
    with pytest.raises(ValueError):
        draft_protocol(client, Transcript(), AGENDA, "Общински съвет", "2026-03-31")
    assert client.calls == []


def test_cli_създава_файл_с_кирилица_без_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = _StubClient(_stub_answer())
    monkeypatch.setattr(draft_module, "client_from_env", lambda: client)

    out = tmp_path / "протокол.json"
    glossary_file = tmp_path / "glossary.txt"
    glossary_file.write_text("Корекция на общинския бюджет\n", encoding="utf-8")

    exit_code = main(
        [
            str(FIXTURES / "mock_meeting.json"),
            "--agenda",
            str(FIXTURES / "mock_meeting_agenda.txt"),
            "--орган",
            "Общински съвет",
            "--дата",
            "2026-03-31",
            "--speakers",
            str(FIXTURES / "mock_meeting_speakers.json"),
            "--glossary",
            str(glossary_file),
            "-o",
            str(out),
        ]
    )

    assert exit_code == 0

    written = out.read_text(encoding="utf-8")
    assert "\\u" not in written
    assert "Общински съвет" in written
    assert "\\u041e" not in written

    parsed = Протокол.model_validate_json(written)
    assert parsed.дата == "2026-03-31"

    user_prompt = client.calls[0][1]
    assert "Иван Петров" in user_prompt
    assert "Росица Георгиева" in user_prompt
    assert "- Корекция на общинския бюджет" in user_prompt


def test_cli_печата_на_стандартния_изход(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(draft_module, "client_from_env", lambda: _StubClient(_stub_answer()))

    exit_code = main(
        [
            str(FIXTURES / "mock_meeting.json"),
            "--agenda",
            str(FIXTURES / "mock_meeting_agenda.txt"),
            "--орган",
            "Общински съвет",
            "--дата",
            "2026-03-31",
        ]
    )

    assert exit_code == 0
    printed = capsys.readouterr().out
    assert "Общински съвет" in printed
    assert "\\u" not in printed
    assert Протокол.model_validate_json(printed).дата == "2026-03-31"


def test_cli_пригрешка_от_llm_връща_едино(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _FailingClient(LlmClient):
        def chat(self, system: str, user: str) -> str:
            from sekretar.llm import LlmError

            raise LlmError("Връзката с модела е неуспешна.")

    monkeypatch.setattr(draft_module, "client_from_env", lambda: _FailingClient())

    exit_code = main(
        [
            str(FIXTURES / "mock_meeting.json"),
            "--agenda",
            str(FIXTURES / "mock_meeting_agenda.txt"),
            "--орган",
            "Общински съвет",
            "--дата",
            "2026-03-31",
            "-o",
            str(tmp_path / "няма.json"),
        ]
    )

    assert exit_code == 1
    assert not (tmp_path / "няма.json").exists()


def test_фикстурата_съдържа_неразбираемо_изказване() -> None:
    transcript = load_transcript(FIXTURES / "mock_meeting.json")
    assert any("(неразбираемо)" in turn.text for turn in transcript.turns)

def test_draft_protocol_подава_числата_с_цифри() -> None:
    client = _StubClient(_stub_answer())
    transcript = Transcript(
        turns=[Turn(speaker="SPEAKER_00", start=0.0, end=5.0, text="Гласуваха дванайсет, против двама.")]
    )
    draft_protocol(client, transcript, AGENDA, "Общински съвет", "2026-03-31")
    user_prompt = client.calls[0][1]
    assert "Гласуваха 12, против двама." in user_prompt


def test_draft_protocol_присъствието_е_от_входа() -> None:
    client = _StubClient(_stub_answer())
    result = draft_protocol(
        client,
        _transcript(),
        AGENDA,
        "Общински съвет",
        "2026-03-31",
        присъстващи=["Иван Петров", "Мария Иванова"],
        отсъстващи=["Георги Димитров"],
    )
    # Каквото и да е върнал моделът, присъствието е това от входа.
    assert result.присъстващи == ["Иван Петров", "Мария Иванова"]
    assert result.отсъстващи == ["Георги Димитров"]
    user_prompt = client.calls[0][1]
    assert "ПРИСЪСТВИЕ:\nПрисъстващи: Иван Петров, Мария Иванова\nОтсъстващи: Георги Димитров" in user_prompt


def test_draft_protocol_без_присъствие_ползва_говорителите() -> None:
    client = _StubClient(_stub_answer())
    result = draft_protocol(
        client,
        _transcript(),
        AGENDA,
        "Общински съвет",
        "2026-03-31",
        speaker_names={"SPEAKER_01": "Димитър Кръстев"},
    )
    # SPEAKER_00 няма име, затова не е в списъка.
    assert result.присъстващи == ["Димитър Кръстев"]
    assert result.отсъстващи == []


def test_draft_protocol_иска_нов_отговор_при_липсваща_точка() -> None:
    """Валиден, но недовършен протокол (само т. 1) се връща на модела за поправка."""
    непълен = Протокол.model_validate_json(_stub_answer())
    непълен.точки = непълен.точки[:1]

    class _Twice(_StubClient):
        def chat(self, system: str, user: str) -> str:
            self.calls.append((system, user))
            return непълен.model_dump_json() if len(self.calls) == 1 else _stub_answer()

    client = _Twice("")
    протокол = draft_protocol(client, _transcript(), AGENDA, "Общински съвет", "2026-03-31")
    assert [т.номер for т in протокол.точки] == [1, 2, 3]
    assert len(client.calls) == 2
    assert "липсват точки от дневния ред: [2, 3]" in client.calls[1][1]


def _long_transcript() -> Transcript:
    """30 изказвания по ~100 знака; най-дългата пауза е преди изказване 16."""
    turns = []
    t = 0.0
    for i in range(30):
        t += 30.0 if i == 16 else 2.0
        turns.append(Turn(speaker="Иван Петров", start=t, end=t + 10, text=f"Изказване {i}. " + "дума " * 18))
        t += 10
    return Transcript(turns=turns)


def test_дълъг_транскрипт_се_дели_при_най_дългата_пауза() -> None:
    transcript = _long_transcript()
    parts = draft_module.split_transcript(transcript, max_chars=3000)
    assert len(parts) == 2
    assert parts[1].turns[0].text.startswith("Изказване 16.")
    assert sum(len(p.turns) for p in parts) == 30
    assert draft_module.split_transcript(transcript, max_chars=100_000) == [transcript]


def _part(точка_1: dict, точка_2: dict) -> str:
    return Протокол(
        орган="Общински съвет", дата="2026-03-31", присъстващи=[], отсъстващи=[],
        точки=[{"номер": 1, "заглавие": AGENDA[0], **точка_1}, {"номер": 2, "заглавие": AGENDA[1], **точка_2},
               {"номер": 3, "заглавие": AGENDA[2], "обсъждане": draft_module.НЕ_Е_ОБСЪЖДАНО_В_ЧАСТТА}],
    ).model_dump_json()


class _PartsClient(LlmClient):
    def __init__(self, answers: list[str]) -> None:
        self.answers = answers
        self.calls: list[str] = []

    def chat(self, system: str, user: str) -> str:
        self.calls.append(user)
        return self.answers.pop(0)


def test_чернова_на_части_се_слива_по_точки() -> None:
    изк = lambda час, текст: {"час": час, "говорител": "Иван Петров", "резюме": текст}  # noqa: E731
    реш = {"текст": "Приема корекцията.", "предложение": None, "гласуване": None}
    client = _PartsClient([
        _part({"обсъждане": "Обсъдиха бюджета.", "изказвания": [изк("00:02", "Предложи корекция.")]},
              {"обсъждане": draft_module.НЕ_Е_ОБСЪЖДАНО_В_ЧАСТТА}),
        _part({"обсъждане": "Гласуваха корекцията.", "изказвания": [изк("03:40", "Подкрепи.")], "решения": [реш]},
              {"обсъждане": "Обсъдиха градината.", "изказвания": [изк("05:00", "Попита за срока.")]}),
    ])
    parts_seen: list[tuple[int, int]] = []
    протокол = draft_protocol(client, _long_transcript(), AGENDA, "Общински съвет", "2026-03-31",
                              max_chars=3000, on_part=lambda n, total: parts_seen.append((n, total)))

    assert parts_seen == [(1, 2), (2, 2)]
    assert "ЧАСТ: Това е част 1 от 2" in client.calls[0] and "предишната част" not in client.calls[0]
    assert "В края на предишната част се обсъждаше точка 1" in client.calls[1]
    т1, т2, т3 = протокол.точки
    assert т1.обсъждане == "Обсъдиха бюджета.\n\nГласуваха корекцията."
    assert [и.час for и in т1.изказвания] == ["00:02", "03:40"] and len(т1.решения) == 1
    assert т2.обсъждане == "Обсъдиха градината." and len(т2.изказвания) == 1
    assert т3.обсъждане == "Не е обсъждано." and т3.изказвания == []


@pytest.mark.parametrize(("час", "очакван"), [
    ("00:06", "00:06"), ("[0:06]", "00:06"), ("00:07", None), ("не е ясно от записа", None), (None, None)])
def test_часът_на_гласуване_е_от_транскрипта(час, очакван) -> None:
    протокол = Протокол.model_validate_json(_stub_answer())
    протокол.точки[0].решения[0].час = час
    result = draft_protocol(_StubClient(протокол.model_dump_json()), _transcript(), AGENDA, "Съвет", "2026-03-31")
    assert result.точки[0].решения[0].час == очакван
