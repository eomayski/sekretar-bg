"""Стенографски протокол: деление, редакция, структура, проверка на думите."""

import json
import re

import pytest

from sekretar.checks import check_protocol, check_wording
from sekretar.llm import LlmClient, LlmError
from sekretar.schema import Изказване, Протокол, Точка
from sekretar.transcript import Transcript
from sekretar.verbatim import draft_verbatim, split_turns

ДНЕВЕН_РЕД = ["Наредба", "Разни"]


def _transcript(*turns: tuple[str, str]) -> Transcript:
    words, out, now = [], [], 0.0
    for speaker, text in turns:
        start = now
        for token in text.split():
            words.append({"word": token, "start": now, "end": now + 0.4, "conf": 0.9})
            now += 0.5
        out.append({"speaker": speaker, "start": start, "end": now, "text": text})
    return Transcript.model_validate({"words": words, "turns": out})


class _Client(LlmClient):
    """Връща откъсите без промяна; ``edits`` подменя отделни отговори подред."""

    def __init__(self, structure='{"начала": [], "решения": []}', edits=()):
        self.structure, self.edits = structure, list(edits)
        self.extra_body: dict = {}
        self.thinking: list[bool] = []

    def chat(self, system, user):
        self.thinking.append("chat_template_kwargs" not in self.extra_body)
        if "ОТКЪСИ:" not in user:
            if isinstance(self.structure, Exception):
                raise self.structure
            return self.structure
        if self.edits:
            return self.edits.pop(0)
        return re.sub(r"(?m)^(#\d+) \[[^\]]*\]", r"\1", user.split("ОТКЪСИ:\n")[1])


def _draft(client, transcript):
    return draft_verbatim(client, transcript, ДНЕВЕН_РЕД, "Съвет", "2026-08-03", присъстващи=["А"])


def test_split_keeps_every_word_and_its_time():
    text = " ".join(f"дума{i}{'.' if i % 10 == 9 else ''}" for i in range(400))
    pieces = split_turns(_transcript(("А", text)), max_chars=500).turns
    assert len(pieces) > 5 and " ".join(p.text for p in pieces) == text
    assert all(p.text.endswith(".") for p in pieces)
    assert pieces[1].start == len(pieces[0].text.split()) * 0.5
    assert pieces[-1].end == 200.0


def test_draft_groups_by_speaker_and_point():
    t = _transcript(("А", "Откривам заседанието."), ("А", "Точка първа е наредбата."), ("Б", "Съгласен съм."),
                    ("А", "Точка втора, разни."))
    client = _Client('{"начала": [{"точка": 1, "откъс": 1}, {"точка": 2, "откъс": 3}], "решения": '
                     '[{"точка": 1, "откъс": 2, "текст": "Приема наредбата."}]}')
    протокол, warnings = _draft(client, t)
    първа, втора = протокол.точки
    assert протокол.вид == "стенографски" and warnings == []
    assert [и.говорител for и in първа.изказвания] == ["А", "Б"]
    assert първа.изказвания[0].резюме == "Откривам заседанието.\nТочка първа е наредбата."
    assert [и.резюме for и in втора.изказвания] == ["Точка втора, разни."]
    assert първа.решения[0].текст == "Приема наредбата."
    assert първа.решения[0].час == "00:03"  # началото на посочения откъс
    assert client.thinking == [False, True] and client.extra_body == {}
    assert check_protocol(протокол, t) == []


def test_point_change_inside_one_turn_still_matches_the_transcript():
    long = " ".join(["Приключваме с наредбата и отиваме нататък."] * 60)
    t = _transcript(("А", long))
    протокол, _ = _draft(_Client('{"начала": [{"точка": 2, "откъс": 1}], "решения": []}'), t)
    assert [len(т.изказвания) for т in протокол.точки] == [1, 1]
    assert check_protocol(протокол, t) == []


def test_shortened_or_missing_piece_is_retried_then_left_raw():
    text = "Това е едно доста дълго изказване с много думи, които не бива да се губят никога."
    t = _transcript(("А", text))
    assert _draft(_Client(edits=["#0 Кратко."]), t)[0].точки[0].изказвания[0].резюме == text
    протокол, warnings = _draft(_Client(edits=["нещо друго", "#0 Кратко."]), t)
    assert протокол.точки[0].изказвания[0].резюме == text
    assert len(warnings) == 1 and "разпознатият текст" in warnings[0]


def test_music_and_fillers_are_dropped():
    t = _transcript(("А", ". . .. ."), ("А", "Ъъ."), ("Б", "Добър ден."))
    протокол, _ = _draft(_Client(edits=["#1 -\n#2 Добър ден."]), t)
    assert [и.резюме for и in протокол.точки[0].изказвания] == ["Добър ден."]
    with pytest.raises(ValueError):
        _draft(_Client(), _transcript(("А", ". . .")))


def test_failed_structure_keeps_the_text():
    протокол, warnings = _draft(_Client(LlmError("не става")), _transcript(("А", "Добър ден, колеги.")))
    assert протокол.точки[0].изказвания and "попълнете ги ръчно" in warnings[0]


def _structure(*начала, решения=()):
    return json.dumps({"начала": list(начала), "решения": list(решения)}, ensure_ascii=False)


РАЗГОВОР = _transcript(("А", "Откривам заседанието."), ("А", "Започваме с наредбата."), ("Б", "Съгласен съм."),
                       ("А", "Следващата точка касае хижата."), ("Б", "Приема се."))


def test_points_outside_the_agenda_are_added_and_marked():
    client = _Client(_structure({"точка": 1, "откъс": 1}, {"точка": 7, "откъс": 3, "заглавие": "Хижа"},
                                решения=[{"точка": 7, "откъс": 4, "текст": "Приема офертата."}]))
    протокол, _ = _draft(client, РАЗГОВОР)
    assert [(т.номер, т.заглавие, т.добавена) for т in протокол.точки] == [
        (1, "Наредба", False), (2, "Разни", False), (3, "Хижа", True)]
    assert [и.резюме for и in протокол.точки[2].изказвания] == ["Следващата точка касае хижата.", "Приема се."]
    assert протокол.точки[2].решения[0].текст == "Приема офертата."
    assert [т.обсъждане for т in протокол.точки] == ["", "Не е обсъждана в записа.", ""]


def test_decision_goes_to_the_point_open_when_it_is_voted():
    def draft(*решения):
        client = _Client(_structure({"точка": 1, "откъс": 1}, {"точка": 2, "откъс": 3},
                                    решения=[{"точка": т, "откъс": о, "текст": "Приема."} for т, о in решения]))
        протокол, warnings = _draft(client, РАЗГОВОР)
        return [len(т.решения) for т in протокол.точки], warnings

    counts, warnings = draft((1, 4))
    assert counts == [0, 1] and len(warnings) == 1
    assert warnings[0].startswith("Точка 2:") and "отнесе към точка 1" in warnings[0]
    # Точка 2 започва в откъс 3 — там решението може да е и по предишната.
    assert draft((1, 3)) == ([1, 0], [])


def test_new_point_shows_the_words_that_announce_it_only_if_they_were_said():
    def draft(основание):
        протокол, warnings = _draft(_Client(_structure(
            {"точка": 1, "откъс": 1}, {"точка": 3, "откъс": 3, "заглавие": "Хижа", "основание": основание})), РАЗГОВОР)
        return протокол.точки[2].основание, warnings

    assert draft("Следващата точка касае хижата") == ("Следващата точка касае хижата", [])
    for quote in ("Преминаваме към точка трета", None):
        said, warnings = draft(quote)
        assert said is None and len(warnings) == 1 and warnings[0].startswith("Точка 3:")


def test_server_error_while_editing_stops_the_draft():
    class Broken(_Client):
        def chat(self, system, user):
            raise LlmError("Сървърът за модели върна грешка: Compute error.")

    with pytest.raises(LlmError, match="Compute error"):
        _draft(Broken(), РАЗГОВОР)


def test_without_agenda_points_come_from_the_recording():
    client = _Client(_structure({"точка": 1, "откъс": 1, "заглавие": "Наредба"}, {"точка": 2, "откъс": 3, "заглавие": "Хижа"}))
    протокол, _ = draft_verbatim(client, РАЗГОВОР, [], "Съвет", "2026-08-03")
    assert [(т.номер, т.заглавие, len(т.изказвания)) for т in протокол.точки] == [(1, "Наредба", 2), (2, "Хижа", 2)]
    # Без намерени преходи текстът пак се запазва.
    протокол, _ = draft_verbatim(_Client(), РАЗГОВОР, [], "Съвет", "2026-08-03")
    assert [(т.номер, т.добавена, len(т.изказвания)) for т in протокол.точки] == [(1, True, 4)]


@pytest.mark.parametrize("structure", [
    _structure({"точка": 3, "откъс": 1}),
    _structure({"точка": 3, "откъс": 1, "заглавие": "Хижа"}, {"точка": 3, "откъс": 3, "заглавие": "Етика"}),
    _structure(решения=[{"точка": 3, "откъс": 4, "текст": "Приема."}])])
def test_unclear_new_points_are_rejected(structure):
    протокол, warnings = _draft(_Client(structure), РАЗГОВОР)
    assert len(протокол.точки) == 2 and "попълнете ги ръчно" in warnings[0]
    assert протокол.точки[1].обсъждане == ""  # не знаем дали не е обсъждана


def test_structure_with_unknown_piece_is_rejected():
    client = _Client('{"начала": [{"точка": 1, "откъс": 77}], "решения": []}')
    _, warnings = _draft(client, _transcript(("А", "Добър ден, колеги.")))
    assert len(client.thinking) == 4 and warnings  # редакция + три опита


def _protocol(text, вид="стенографски"):
    return Протокол(вид=вид, орган="Съвет", дата="2026-08-03", присъстващи=[], отсъстващи=[], точки=[
        Точка(номер=1, заглавие="Наредба", обсъждане="", изказвания=[Изказване(час="00:00", говорител="А", резюме=text)])])


СКАЗАНО = "до влизането на на наредбата по член трийсет и шест ъъ прилагаме старите критерии"


def test_wording_accepts_editing_and_finds_added_words():
    t = _transcript(("А", СКАЗАНО))
    assert check_wording(_protocol("До влизането на Наредбата по чл. 36 прилагаме старите критерии."), t) == []
    warnings = check_wording(_protocol("До влизането в сила на наредбата по чл. 36 прилагаме старите критерии."), t)
    assert len(warnings) == 1 and "[00:01] „сила“" in warnings[0]


def test_wording_finds_omitted_passage_but_not_repetition():
    passage = "министерството отказа категорично предложената редакция заради европейското право и съдебната практика"
    said = f"Колеги, започваме. {passage} Това е всичко."
    assert "изпуснат текст" in check_wording(_protocol("Колеги, започваме. Това е всичко."), _transcript(("А", said)))[0]
    twice = _transcript(("А", f"{passage} {passage}"))
    assert check_wording(_protocol(passage), twice) == []


def test_wording_skips_summaries_and_statements_changed_by_the_secretary():
    t = _transcript(("А", СКАЗАНО))
    added = _protocol("До влизането в сила на наредбата прилагаме старите критерии.")
    assert check_wording(_protocol(added.точки[0].изказвания[0].резюме, вид="резюме"), t) == []
    assert check_wording(added, t, machine=added)
    assert check_wording(added, t, machine=_protocol("друго")) == []


def test_speaker_name_copied_by_the_model_is_removed():
    t = _transcript(("Иван Петров", "Добър ден, колеги."), ("Иван Петров", "Иван Петров: така се казвам, пише го."))
    протокол, _ = _draft(_Client(edits=["#0 [Иван Петров]: Добър ден, колеги.\n#1 Иван Петров: Така се казвам."]), t)
    assert протокол.точки[0].изказвания[0].резюме == "Добър ден, колеги.\nТака се казвам."


def test_wording_ignores_respelling_and_numbers():
    t = _transcript(("А", "адвокат ивагурова поиска хиляда осем стотин и педесет евро"))
    assert check_wording(_protocol("Адвокат Ива Згурова поиска 1850 евро."), t) == []


def test_wording_still_checks_statements_the_secretary_split_or_merged():
    t = _transcript(("А", СКАЗАНО))
    text = "До влизането в сила на наредбата прилагаме старите критерии."
    whole = _protocol(text)

    def rows(*statements):
        p = _protocol("")
        p.точки[0].изказвания = [Изказване(час=ч, говорител="А", резюме=т) for ч, т in statements]
        return p

    split = rows(("00:00", "До влизането в сила"), ("00:02", "на наредбата прилагаме старите критерии."))
    assert any("„сила“" in w for w in check_wording(split, t, machine=whole))
    assert any("„сила“" in w for w in check_wording(whole, t, machine=split))  # слети
    # Само съкратено изказване е редакция на секретаря, не деление.
    assert check_wording(rows(("00:00", "До влизането в сила")), t, machine=whole) == []
