"""Опашка от задачи в базата и стъпките на pipeline-а.

Опашката е таблицата ``jobs``, а не Celery/RQ: на 8 GB видеокарта ASR и LLM
не могат да вървят едновременно, така че задачите и без това се изпълняват
една по една от един работник (``python -m sekretar.worker``). RQ не работи
под Windows, а Celery би добавил Redis само за да подрежда задачите.

Стъпките се верижат: транскрипция → чернова → проверка с втори модел (ако е избрана
за заседанието или в общите настройки, :mod:`sekretar.settings`) → „за преглед“.
Проверката е корекция при резюме и второ мнение при стенографски протокол; второ
мнение може да се поиска и за готов протокол.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from sekretar import db, second_listener, settings
from sekretar.checks import check_protocol
from sekretar.glossary import Речник, apply_glossary, parse_glossary, with_names
from sekretar.llm import LlmClient, OpenAICompatClient
from sekretar.llm.server import free_gpu, load_for
from sekretar.redo_speakers import Избор, Промяна, changes, compare_apart, rename_statements, rename_turns
from sekretar.schema import РЕЗЮМЕ, СТЕНОГРАФСКИ, Протокол
from sekretar.transcript import Transcript, Word, format_transcript

log = logging.getLogger(__name__)

Handler = Callable[[Session, db.Meeting], None]

ТРАНСКРИПЦИЯ = "транскрипция"
ЧЕРНОВА = "чернова"
КОРЕКЦИЯ = "корекция"
ВТОРО_МНЕНИЕ = "второ мнение"
ТОЧКИ = "определяне на точките"
ГОВОРИТЕЛИ = "определяне на говорителите"


def _now() -> datetime:
    return datetime.now(UTC)


class _Reporter:
    """Записва напредъка на задачата в отделна сесия — работата по нея още не е записана."""

    def __init__(self, session_factory: sessionmaker, job_id: int) -> None:
        self.session_factory = session_factory
        self.job_id = job_id
        self.data: dict = {}
        self.written = 0.0

    def __call__(self, fields: dict) -> None:
        stage_changed = "етап" in fields and fields["етап"] != self.data.get("етап")
        self.data.update(fields)
        now = time.monotonic()
        if not stage_changed and now - self.written < 2:
            return
        self.written = now
        with self.session_factory() as session:
            session.execute(update(db.Job).where(db.Job.id == self.job_id).values(progress=dict(self.data)))
            session.commit()


_reporter: ContextVar[_Reporter | None] = ContextVar("reporter", default=None)


def report_progress(fields: dict) -> None:
    """Напредък на текущата задача (за екрана). Извън работника не прави нищо."""
    reporter = _reporter.get()
    if reporter is not None:
        reporter(fields)


# Токени (с мисленето) на знак от входа, докато няма завършена задача за сравнение:
# точки 5–7 — ~31 000 токена за ~50 000 знака транскрипт.
_TOKENS_PER_CHAR = {("чернова", РЕЗЮМЕ): 0.6, ("чернова", СТЕНОГРАФСКИ): 0.45,
                    ("второ мнение", СТЕНОГРАФСКИ): 0.25, ("второ мнение", РЕЗЮМЕ): 0.25,
                    ("определяне на точките", СТЕНОГРАФСКИ): 0.15}


class _Parts:
    """Напредък на чернова на части: токените се натрупват през частите."""

    def __init__(self) -> None:
        self.done = {"токени": 0, "мислене": 0}
        self.current = {"токени": 0, "мислене": 0}

    def __call__(self, fields: dict) -> None:
        fields = dict(fields)
        for key in self.done:
            if key in fields:
                self.current[key] = fields[key]
                fields[key] += self.done[key]
        report_progress(fields)

    def part(self, номер: int, брой: int) -> None:
        for key in self.done:
            self.done[key] += self.current[key]
            self.current[key] = 0
        report_progress({"част": номер, "части": брой})


def _expect(session: Session, kind: str, chars: int, вид: str = РЕЗЮМЕ, външен: bool = False) -> None:
    """Очакваните токени по последната завършена задача от същия вид (и вид протокол).

    За външен модел няма очаквани: колко мисли, не се вижда."""
    if външен:
        report_progress({"вид": вид, "знаци": chars, "очаквани": None, "външен": True})
        return
    done = session.scalars(
        select(db.Job).where(db.Job.kind == kind, db.Job.status == "готова", db.Job.progress.is_not(None))
        .order_by(db.Job.id.desc())
    )
    ratio = _TOKENS_PER_CHAR.get((kind, вид))
    for job in done:
        if job.progress.get("външен"):
            continue
        if job.progress.get("вид", РЕЗЮМЕ) == вид and job.progress.get("токени") and job.progress.get("знаци"):
            ratio = job.progress["токени"] / job.progress["знаци"]
            break
    report_progress({"вид": вид, "знаци": chars, "очаквани": round(chars * ratio) if ratio else None})


def enqueue(session: Session, meeting: db.Meeting, kind: str) -> db.Job:
    """Добавя задача; заседанието минава в състояние „<kind> чака“."""
    job = db.Job(meeting=meeting, kind=kind)
    session.add(job)
    meeting.status = f"{kind} чака"
    return job


def claim_next(session: Session) -> db.Job | None:
    """Взема най-старата чакаща задача и я маркира „работи“."""
    job = session.scalars(
        select(db.Job).where(db.Job.status == "чака").order_by(db.Job.id)
        .limit(1).with_for_update(skip_locked=True)
    ).first()
    if job is None:
        return None
    job.status = "работи"
    job.started_at = _now()
    job.meeting.status = job.kind
    session.commit()
    return job


def recover(session: Session) -> int:
    """При старт на работника: задачи „работи“ са прекъснати (срив, рестарт)."""
    jobs = session.scalars(select(db.Job).where(db.Job.status == "работи")).all()
    for job in jobs:
        job.status = "грешка"
        job.error = "прекъсната — работникът е спрян по време на задачата"
        job.finished_at = _now()
        job.meeting.status = "грешка"
    session.commit()
    return len(jobs)


def run_once(session_factory: sessionmaker, handlers: dict[str, Handler]) -> bool:
    """Изпълнява една задача. Връща False, ако опашката е празна."""
    with session_factory() as session:
        job = claim_next(session)
        if job is None:
            return False
        reporter = _Reporter(session_factory, job.id)
        token = _reporter.set(reporter)
        try:
            handlers[job.kind](session, job.meeting)
        except Exception as exc:  # всяка грешка остава в задачата за секретаря
            session.rollback()
            job = session.get(db.Job, job.id)
            job.status = "грешка"
            job.error = f"{type(exc).__name__}: {exc}"[:2000]
            job.meeting.status = "грешка"
        else:
            job.status = "готова"
        finally:
            _reporter.reset(token)
        job.finished_at = _now()
        if reporter.data:
            job.progress = dict(reporter.data)
        session.commit()
    return True


def add_version(
    session: Session,
    meeting: db.Meeting,
    kind: str,
    протокол: Протокол,
    review: list[dict] | None = None,
    warnings: list[str] | None = None,
    model: str | None = None,
) -> db.ProtocolVersion:
    """Нова версия на протокола. След одобрение протоколът не се променя."""
    if any(v.approved for v in meeting.versions):
        raise ValueError("Протоколът е одобрен и не може да се променя.")
    number = max((v.version for v in meeting.versions), default=0) + 1
    version = db.ProtocolVersion(
        meeting=meeting, version=number, kind=kind, data=протокол.model_dump(mode="json"),
        review=review or [], warnings=warnings or [], model=model,
    )
    session.add(version)
    return version


def _same_warning(warning: str) -> str:
    """Предупреждение с час е същото и когато точката му е получила друг номер."""
    return re.sub(r"^Точка \d+", "", warning) if "[" in warning else warning


def keep_checked(checked: list[str] | None, warnings: list[str]) -> list[str]:
    """Отбелязаното като проверено, което още важи. Променено предупреждение се проверява наново."""
    done = {_same_warning(w) for w in checked or []}
    return [w for w in warnings if _same_warning(w) in done]


def save_edit(
    session: Session, meeting: db.Meeting, протокол: Протокол, warnings: list[str],
    base: int | None = None, saved_at: datetime | None = None,
) -> db.ProtocolVersion:
    """Записва промените на секретаря — върху последната редакция или като нова.

    ``base`` е версията, която е отворена. Презаписва се само последната редакция:
    написаното от модел остава (с него се сравняват редакциите), а стара версия,
    отворена за редакция, не бива да изтрие по-новата. ``saved_at`` пази от запис
    върху промени, направени в друг прозорец.
    """
    current = latest(meeting)
    opened = next((v for v in meeting.versions if v.version == base), current)
    checked = keep_checked(opened.checked if opened else None, warnings)
    if base is None or current is None or current.version != base or current.kind != "редакция":
        version = add_version(session, meeting, "редакция", протокол, warnings=warnings)
        version.checked = checked
        return version
    if current.approved:
        raise ValueError("Протоколът е одобрен и не може да се променя.")
    if saved_at is not None and saved_at != current.created_at:
        raise ValueError("Тази редакция е записана междувременно от друг прозорец. "
                         "Изберете „Нова редакция“, за да не се загуби нито едната.")
    current.data, current.warnings, current.created_at = протокол.model_dump(mode="json"), warnings, _now()
    current.checked = checked
    return current


def machine_draft(meeting: db.Meeting) -> Протокол | None:
    """Последната версия, писана от модел — с нея се познават редакциите на секретаря."""
    source = machine_source(meeting)
    return Протокол.model_validate(source.machine or source.data) if source else None


def machine_source(meeting: db.Meeting) -> db.ProtocolVersion | None:
    """Последната версия, която носи текста на модела и списъка от втория модел."""
    return next((v for v in reversed(meeting.versions) if v.source), None)


def delete_version(session: Session, meeting: db.Meeting, version: db.ProtocolVersion) -> None:
    """Изтрива чернова или редакция; поне една версия остава.

    Редакцията след изтрита чернова наследява текста на модела и списъка за преглед — иначе
    проверките биха я сравнявали с друга чернова и биха спрели да виждат дописаното от модела.
    """
    if any(v.approved for v in meeting.versions):
        raise ValueError("Протоколът е одобрен и не може да се променя.")
    if len(meeting.versions) == 1:
        raise ValueError("Това е единствената версия на протокола — тя остава.")
    if any(j.status in ("чака", "работи") for j in meeting.jobs):
        raise ValueError("Има незавършена задача за това заседание — изтрийте версията, след като приключи.")
    following = next((v for v in meeting.versions if v.version > version.version), None)
    if version.source and following is not None and not following.source:
        following.machine = version.machine or version.data
        following.review = version.review
    session.delete(version)


def latest(meeting: db.Meeting) -> db.ProtocolVersion | None:
    return meeting.versions[-1] if meeting.versions else None


def transcript_of(meeting: db.Meeting) -> Transcript:
    if meeting.transcript is None:
        raise ValueError("Заседанието още няма транскрипт.")
    transcript = Transcript.model_validate(meeting.transcript.data)
    transcript.second = [Word.model_validate(w) for w in meeting.transcript.second or []]
    return transcript


def glossary_of(organization: db.Organization) -> Речник:
    """Речникът на организацията заедно с имената на членовете."""
    return with_names(parse_glossary(organization.glossary), organization.members or [])


def glossary_terms(meeting: db.Meeting) -> list[str]:
    return glossary_of(meeting.organization).terms()


def protocol_kind(organization: db.Organization) -> str:
    return organization.protocol_kind or РЕЗЮМЕ


def voiceprints_path(slug: str) -> Path:
    return Path(os.environ.get("SEKRETAR_VOICEPRINTS_DIR", "data/voiceprints")) / f"{slug}.json"


# --- Стъпки ---------------------------------------------------------------


def transcribe_meeting(session: Session, meeting: db.Meeting) -> None:
    """bgmasr → речник → имена от гласовите отпечатъци (ако има библиотека)."""
    from sekretar.transcribe import load_audio, transcribe_apart

    common = settings.load()
    device = (meeting.options or {}).get("asr_device") or common.asr_device
    if device != "cpu":
        report_progress({"етап": "освобождава видеокартата"})
        free_gpu(common.base_url, common.api_key)
    report_progress({"етап": "разпознава речта"})
    result = transcribe_apart(
        meeting.recording_path, os.environ.get("SEKRETAR_BGMASR_DIR", "bgmasr"),
        device=None if device == "auto" else device,
    )
    apply_glossary(result, glossary_of(meeting.organization))
    identification: list[dict] = []
    library = voiceprints_path(meeting.organization.slug)
    if library.exists():
        from sekretar.voiceprints import Embedder, identify, load_library, relabel

        report_progress({"етап": "разпознава гласовете"})
        results = identify(Embedder(), load_audio(meeting.recording_path), result["turns"],
                           load_library(library))
        result = relabel(result, results)
        identification = [asdict(r) for r in results]
    save_transcript(session, meeting, result, identification)
    enqueue(session, meeting, ЧЕРНОВА)


def save_transcript(
    session: Session, meeting: db.Meeting, data: dict, identification: list[dict] | None = None
) -> None:
    if meeting.transcript is not None:
        session.delete(meeting.transcript)
        session.flush()
    session.add(db.Transcript(meeting=meeting, data=data, identification=identification or []))
    session.flush()
    session.refresh(meeting)


def _load_model(client: LlmClient) -> LlmClient:
    """Зарежда модела на клиента, ако е локален."""
    if isinstance(client, OpenAICompatClient):
        report_progress({"етап": "зарежда модела"})
        load_for(client)
    return client


def is_external(meeting: db.Meeting, role: str) -> bool:
    """Дали за заседанието е избран външен модел: ``role`` е „draft“ или „check“."""
    return bool((meeting.options or {}).get(f"external_{role}"))


def _model_for(meeting: db.Meeting, role: str) -> LlmClient:
    """Клиентът за черновата или за проверката — локален, освен ако е избран външен."""
    common = settings.load()
    if is_external(meeting, role):
        # Потвърдено е изпращане към точно тази услуга — смяната в настройките не важи за него.
        if (meeting.options or {}).get("external_to") != common.external_url:
            raise ValueError("Външната услуга в „Настройки“ е сменена след избора за това заседание — изберете отново.")
        client = common.external_client()
        report_progress({"етап": f"изпраща към външния модел {client.model}"})
        return client
    return _load_model(common.draft_client() if role == "draft" else common.proofread_client())


def _model_name(client: LlmClient) -> str | None:
    name = getattr(client, "model", None)
    return f"{name} (външен)" if name and getattr(client, "external", False) else name


def _listen_again(session: Session, meeting: db.Meeting) -> list[str]:
    """Вторият модел за реч чува записа веднъж за транскрипт. Проблем с него не спира черновата."""
    if meeting.transcript is None or meeting.transcript.second is not None:
        return []

    def percent(done: int) -> None:
        report_progress({"етап": f"сравнява с втори модел за реч ({done} %)"})

    percent(0)
    try:
        words = second_listener.listen(meeting.recording_path, percent, settings.load().second_model)
    except Exception as exc:  # noqa: BLE001 — показва се на секретаря
        log.warning("Вторият модел за реч не успя: %s", exc)
        return [f"Чутото не е сравнено с втория модел за реч: {str(exc)[-200:]}."]
    meeting.transcript.second = words
    session.commit()  # иначе заключената база спира напредъка, а чутото се губи при грешка в черновата
    return []


def draft_meeting(
    session: Session,
    meeting: db.Meeting,
    client: LlmClient | None = None,
    with_proofread: bool | None = None,
) -> None:
    """Чернова от LLM-а — резюме или стенографски протокол според организацията.

    След нея се пуска проверка с втория модел, ако е избрана за заседанието или в
    общите настройки: корекция на резюме, второ мнение за стенографски протокол.
    """
    from sekretar.draft import draft_protocol
    from sekretar.verbatim import draft_verbatim

    common = settings.load()
    unheard = _listen_again(session, meeting) if common.second_listener else []
    transcript = transcript_of(meeting)
    glossary = glossary_terms(meeting)
    вид = protocol_kind(meeting.organization)
    _expect(session, ЧЕРНОВА, len(format_transcript(transcript)), вид, is_external(meeting, "draft"))
    client = client or _model_for(meeting, "draft")
    parts = _Parts()
    client.on_progress = parts
    inputs = dict(glossary=glossary or None, присъстващи=meeting.present, отсъстващи=meeting.absent,
                  on_part=parts.part)
    args = (client, transcript, meeting.agenda, meeting.organization.name, meeting.date)
    warnings: list[str] = []
    if вид == СТЕНОГРАФСКИ:
        протокол, warnings = draft_verbatim(*args, **inputs)
    else:
        протокол = draft_protocol(*args, **inputs)
    add_version(session, meeting, ЧЕРНОВА, протокол,
                warnings=unheard + warnings + check_protocol(протокол, transcript, glossary=glossary),
                model=_model_name(client))
    if with_proofread is None:
        with_proofread = (meeting.options or {}).get("proofread", common.proofread)
    if with_proofread:
        enqueue(session, meeting, ВТОРО_МНЕНИЕ if вид == СТЕНОГРАФСКИ else КОРЕКЦИЯ)
    else:
        meeting.status = "за преглед"


def proofread_meeting(session: Session, meeting: db.Meeting, client: LlmClient | None = None) -> None:
    """Езикова корекция на последната версия; списъкът за преглед се пази с нея."""
    from sekretar.proofread import proofread

    current = latest(meeting)
    if current is None:
        raise ValueError("Няма чернова за корекция.")
    if current.data.get("вид") == СТЕНОГРАФСКИ:
        # Пряката реч не се коригира (правилата са за трето лице, минало време).
        second_opinion_meeting(session, meeting, client)
        return
    glossary = glossary_terms(meeting)
    _expect(session, КОРЕКЦИЯ, len(json.dumps(current.data, ensure_ascii=False)), външен=is_external(meeting, "check"))
    client = client or _model_for(meeting, "check")
    client.on_progress = report_progress
    after, review = proofread(client, Протокол.model_validate(current.data), glossary)
    add_version(session, meeting, КОРЕКЦИЯ, after, review=[r.model_dump() for r in review],
                warnings=check_protocol(after, transcript_of(meeting), glossary=glossary),
                model=_model_name(client))
    meeting.status = "за преглед"


def second_opinion_meeting(session: Session, meeting: db.Meeting, client: LlmClient | None = None) -> None:
    """Вторият модел определя точките и решенията отново; разликите отиват в списъка за преглед.

    Сравнява се с последната версия, с редакциите. Текстът и версиите не се променят:
    списъкът се пази с версията от модела, към която са редакциите.
    """
    from sekretar.second_opinion import ВИД, second_opinion

    if not meeting.versions:
        raise ValueError("Няма протокол за проверка.")

    transcript = transcript_of(meeting)
    _expect(session, ВТОРО_МНЕНИЕ, len(format_transcript(transcript)), latest(meeting).data.get("вид", РЕЗЮМЕ),
            is_external(meeting, "check"))
    client = client or _model_for(meeting, "check")
    parts = _Parts()
    client.on_progress = parts

    def current() -> Протокол:
        session.expire_all()  # секретарят може да е записал, докато моделът мисли
        return Протокол.model_validate(latest(meeting).data)

    review = second_opinion(client, current, transcript, meeting.agenda, meeting.organization.name, meeting.date,
                            glossary_terms(meeting), parts.part)
    machine = machine_source(meeting) or meeting.versions[0]
    # Повторно мнение: вече провереното не се връща за преглед.
    key = lambda r: (r["час"], r["причина"], r["след"])  # noqa: E731
    done = {key(r) for r in machine.review if r["вид"] == ВИД and r.get("прегледано")}
    fresh = [r.model_dump() for r in review]
    machine.review = [r for r in machine.review if r["вид"] != ВИД] + [
        {**r, "прегледано": r["прегледано"] or key(r) in done} for r in fresh]
    meeting.status = "за преглед"


def redo_points_meeting(session: Session, meeting: db.Meeting, client: LlmClient | None = None) -> None:
    """Определя наново само точките на стенографски протокол — в нова редакция.

    Изказванията и решенията се преместват, без да се променят. Старите версии остават.
    """
    from sekretar.points import find_points, move_to_points

    current = latest(meeting)
    if current is None or current.data.get("вид") != СТЕНОГРАФСКИ:
        raise ValueError("Точките се определят наново само на стенографски протокол.")
    transcript = transcript_of(meeting)
    glossary = glossary_terms(meeting)
    _expect(session, ТОЧКИ, len(format_transcript(transcript)), СТЕНОГРАФСКИ, is_external(meeting, "draft"))
    client = client or _model_for(meeting, "draft")
    parts = _Parts()
    client.on_progress = parts
    agenda = list(meeting.agenda)
    found = find_points(client, Протокол.model_validate(current.data), transcript, agenda, glossary, parts.part)
    session.expire_all()  # секретарят може да е записал, докато моделът мисли
    current = latest(meeting)
    протокол, warnings = move_to_points(Протокол.model_validate(current.data), found, transcript, agenda)
    machine = machine_draft(meeting)
    if machine is not None:  # разделените изказвания да не изглеждат като промени на секретаря
        machine, _ = move_to_points(machine, found, transcript, agenda)
    warnings += check_protocol(протокол, transcript, glossary=glossary, machine=machine)
    checked = keep_checked(current.checked, warnings)
    add_version(session, meeting, "редакция", протокол, warnings=warnings).checked = checked
    meeting.status = "за преглед"


def has_voices(organization: db.Organization) -> bool:
    from sekretar.voiceprints import load_library

    return bool(load_library(voiceprints_path(organization.slug)))


def identify_speakers_meeting(session: Session, meeting: db.Meeting) -> None:
    """Сравнява изказванията с гласовите проби. Само предложения — вж. :func:`apply_speakers`."""
    if not has_voices(meeting.organization):
        raise ValueError("Организацията няма гласови проби.")
    transcript = transcript_of(meeting)
    report_progress({"етап": "сравнява гласовете"})
    results = compare_apart(meeting.recording_path, transcript, voiceprints_path(meeting.organization.slug),
                            lambda n, total: report_progress({"част": n, "части": total}))
    session.expire_all()  # междувременно транскриптът може да е поправен
    meeting.transcript.identification = results
    meeting.status = "за преглед"


def speaker_changes(meeting: db.Meeting) -> list[Промяна] | None:
    """Предложенията от последното сравнение; None, ако няма такова за този транскрипт."""
    done = [j.kind for j in meeting.jobs if j.status == "готова" and j.kind in (ГОВОРИТЕЛИ, ТРАНСКРИПЦИЯ)]
    if meeting.transcript is None or not done or done[-1] != ГОВОРИТЕЛИ:
        return None
    return changes(transcript_of(meeting), meeting.transcript.identification)


def apply_speakers(session: Session, meeting: db.Meeting, chosen: list[Избор]) -> None:
    """Избраните имена влизат в транскрипта и в нова редакция на протокола; старите версии остават."""
    offered = {(c.начало, c.сега, c.предложено) for c in speaker_changes(meeting) or []}
    if not chosen or any((c.начало, c.сега, c.предложено) not in offered for c in chosen):
        raise ValueError("Предложенията са остарели — отворете ги отново.")
    before = transcript_of(meeting)
    after = rename_turns(before, chosen)
    stored = meeting.transcript
    if stored.original is None:
        stored.original = stored.data
    stored.data, stored.edited_at = after.model_dump(mode="json"), _now()
    current = latest(meeting)
    if current is None:
        return
    протокол, changed, warnings = rename_statements(Протокол.model_validate(current.data), before, after)
    if not changed and not warnings:
        return
    warnings += check_protocol(протокол, after, glossary=glossary_terms(meeting), machine=machine_draft(meeting))
    checked = keep_checked(current.checked, warnings)
    add_version(session, meeting, "редакция", протокол, warnings=warnings).checked = checked


HANDLERS: dict[str, Handler] = {
    ТРАНСКРИПЦИЯ: transcribe_meeting,
    ЧЕРНОВА: draft_meeting,
    КОРЕКЦИЯ: proofread_meeting,
    ВТОРО_МНЕНИЕ: second_opinion_meeting,
    ТОЧКИ: redo_points_meeting,
    ГОВОРИТЕЛИ: identify_speakers_meeting,
}
