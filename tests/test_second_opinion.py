"""Второ мнение: кои разлики между двата модела стигат до секретаря."""

import json

from sekretar.llm import LlmClient
from sekretar.schema import Гласуване, Изказване, Протокол, Решение, Точка
from sekretar.second_opinion import compare, second_opinion
from sekretar.transcript import Transcript, format_timestamp
from sekretar.verbatim import Structure, _Решение

ТЕКСТОВЕ = ["Откривам заседанието.", "Започваме с наредбата.", "Който е за, да гласува.", "Следващата точка касае хижата.",
            "Приема се единодушно."]


def _transcript():
    """Пет откъса през две минути и половина."""
    words, turns = [], []
    for i, text in enumerate(ТЕКСТОВЕ):
        start = i * 150.0
        tokens = text.split()
        words += [{"word": w, "start": start + k, "end": start + k + 0.5, "conf": 0.9} for k, w in enumerate(tokens)]
        turns.append({"speaker": "АБ"[i % 2], "start": start, "end": start + len(tokens), "text": text})
    return Transcript.model_validate({"words": words, "turns": turns})


class _Client(LlmClient):
    def __init__(self, начала=(), решения=(), answer=None):
        self.answer = answer or json.dumps({"начала": list(начала), "решения": list(решения)}, ensure_ascii=False)

    def chat(self, system, user):
        return self.answer


def _протокол(*точки):
    """Точка: (заглавие, откъси, решения [(откъс, текст, за)])."""
    return Протокол(вид="стенографски", орган="Съвет", дата="2026-08-03", присъстващи=[], отсъстващи=[], точки=[
        Точка(номер=n, заглавие=заглавие, обсъждане="",
              изказвания=[Изказване(час=format_timestamp(i * 150), говорител="А", резюме=ТЕКСТОВЕ[i]) for i in откъси],
              решения=[Решение(текст=т, час=format_timestamp(i * 150), гласуване=Гласуване(за=за)) for i, т, за in решения])
        for n, (заглавие, откъси, решения) in enumerate(точки, start=1)])


РЕШЕНИЕ = "Приема наредбата за адвокатските възнаграждения."
ДВЕ = _протокол(("Наредба", [0, 1, 2], [(2, РЕШЕНИЕ, 9)]), ("Хижа", [3, 4], []))
НАЧАЛА = [{"точка": 1, "откъс": 1, "заглавие": "Наредбата"}, {"точка": 2, "откъс": 3, "заглавие": "Хижата"}]


def _решение(текст=РЕШЕНИЕ, откъс=2, за=9):
    return {"точка": 1, "откъс": откъс, "текст": текст, "гласуване": {"за": за}}


def _мнение(протокол, client, agenda=()):
    return [(r.час, r.причина, r.след) for r in second_opinion(client, протокол, _transcript(), list(agenda))]


def test_agreement_is_said_and_needs_no_review():
    [item] = second_opinion(_Client(НАЧАЛА, [_решение()]), ДВЕ, _transcript(), [])
    assert item.прегледано and "същите точки и решения" in item.причина


def test_extra_and_missing_points():
    [(час, причина, _)] = _мнение(ДВЕ, _Client(НАЧАЛА[:1], [_решение()]))
    assert час == "07:30" and "„Хижа“" in причина and "не намира нова точка" in причина
    една = _протокол(("Наредба", [0, 1, 2, 3, 4], [(2, РЕШЕНИЕ, 9)]))
    [(час, причина, _)] = _мнение(една, _Client(НАЧАЛА, [_решение()]))
    assert час == "07:30" and "„Хижата“" in причина and "няма нова точка" in причина


def test_different_agenda_point():
    agenda = ["Наредба", "Хижа", "Етика"]
    [(час, причина, _)] = _мнение(ДВЕ, _Client([{"точка": 3, "откъс": 3}], [_решение()]), agenda)
    assert час == "07:30" and "„Хижа“" in причина and "„Етика“" in причина


def test_decisions_and_votes():
    [(час, причина, след)] = _мнение(ДВЕ, _Client(НАЧАЛА))
    assert час == "05:00" and "не намира това решение" in причина and след == РЕШЕНИЕ
    друго = "Отпуска средства за ремонт на хижа Витоша."
    [(час, причина, след)] = _мнение(ДВЕ, _Client(НАЧАЛА, [_решение(), _решение(друго, 4)]))
    assert час == "10:00" and "няма в протокола" in причина and след == друго
    [(_, причина, _)] = _мнение(ДВЕ, _Client(НАЧАЛА, [_решение(за=11)]))
    assert причина == "Гласували „за“: в протокола са 9, а според втория модел — 11."


def test_one_decision_split_in_two_is_not_a_difference():
    цяло = "Определя за основен представител Борислав Вълчев, а за резервен представител Елисавета Йотова."
    протокол = _протокол(("Наредба", [0, 1, 2], [(2, цяло, None)]), ("Хижа", [3, 4], []))
    части = [_решение("Определя за основен представител Борислав Вълчев.", за=None),
             _решение("Определя за резервен представител Елисавета Йотова.", за=None)]
    [item] = second_opinion(_Client(НАЧАЛА, части), протокол, _transcript(), [])
    assert item.прегледано


def test_summary_time_is_the_whole_turn():
    """Точката и гласуването са в края на 10-минутна реплика, а резюмето пише началото ѝ."""
    t = _transcript()
    t = t.model_copy(update={"turns": [t.turns[0], t.turns[1].model_copy(
        update={"end": 610.0, "text": " ".join(ТЕКСТОВЕ[1:])})]})
    протокол = _протокол(("Наредба", [0, 1], [(1, РЕШЕНИЕ, 9)]), ("Хижа", [1], []))
    found = Structure(starts={0: 1, 3: 2}, добавени={1: "Наредба", 2: "Хижа"},
                      decisions=[_Решение(точка=1, откъс=2, текст=РЕШЕНИЕ)])
    pieces = _transcript().turns
    turns = [(u.start, u.end) for u in t.turns]
    assert not compare(протокол, found, pieces, [0, 1, 2, 3, 4], [], turns)[0].прегледано
    протокол.вид = "резюме"
    assert compare(протокол, found, pieces, [0, 1, 2, 3, 4], [], turns)[0].прегледано


def test_no_answer_means_not_checked_and_not_wrong():
    [(час, причина, _)] = _мнение(ДВЕ, _Client(answer="не е json"))
    assert час == "00:00" and "няма второ мнение" in причина
