"""Опашка от задачи в базата и стъпките на pipeline-а.

Опашката е таблицата ``jobs``, а не Celery/RQ: на 8 GB видеокарта ASR и LLM
не могат да вървят едновременно, така че задачите и без това се изпълняват
една по една от един работник (``python -m sekretar.worker``). RQ не работи
под Windows, а Celery би добавил Redis само за да подрежда задачите.

Стъпките се верижат: транскрипция → чернова → корекция (ако е зададен
``SEKRETAR_PROOFREAD_MODEL``) → „за преглед“ от секретаря.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sekretar import db
from sekretar.checks import check_protocol
from sekretar.glossary import apply_glossary, parse_glossary
from sekretar.llm import LlmClient, OpenAICompatClient, client_from_env
from sekretar.schema import Протокол
from sekretar.transcript import Transcript

Handler = Callable[[Session, db.Meeting], None]

ТРАНСКРИПЦИЯ = "транскрипция"
ЧЕРНОВА = "чернова"
КОРЕКЦИЯ = "корекция"


def _now() -> datetime:
    return datetime.now(UTC)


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
        job.finished_at = _now()
        session.commit()
    return True


def add_version(
    session: Session,
    meeting: db.Meeting,
    kind: str,
    протокол: Протокол,
    review: list[dict] | None = None,
    warnings: list[str] | None = None,
) -> db.ProtocolVersion:
    """Нова версия на протокола. След одобрение протоколът не се променя."""
    if any(v.approved for v in meeting.versions):
        raise ValueError("Протоколът е одобрен и не може да се променя.")
    number = max((v.version for v in meeting.versions), default=0) + 1
    version = db.ProtocolVersion(
        meeting=meeting, version=number, kind=kind, data=протокол.model_dump(mode="json"),
        review=review or [], warnings=warnings or [],
    )
    session.add(version)
    return version


def latest(meeting: db.Meeting) -> db.ProtocolVersion | None:
    return meeting.versions[-1] if meeting.versions else None


def transcript_of(meeting: db.Meeting) -> Transcript:
    if meeting.transcript is None:
        raise ValueError("Заседанието още няма транскрипт.")
    return Transcript.model_validate(meeting.transcript.data)


def glossary_terms(meeting: db.Meeting) -> list[str]:
    return parse_glossary(meeting.organization.glossary).terms()


# --- Стъпки ---------------------------------------------------------------


def transcribe_meeting(session: Session, meeting: db.Meeting) -> None:
    """bgmasr → речник → имена от гласовите отпечатъци (ако има библиотека)."""
    from sekretar.transcribe import load_audio, transcribe

    result = transcribe(
        meeting.recording_path,
        os.environ.get("SEKRETAR_BGMASR_DIR", "bgmasr"),
        device=os.environ.get("SEKRETAR_ASR_DEVICE") or None,
    )
    apply_glossary(result, parse_glossary(meeting.organization.glossary))
    identification: list[dict] = []
    library = Path(os.environ.get("SEKRETAR_VOICEPRINTS_DIR", "data/voiceprints")) / (
        f"{meeting.organization.slug}.json"
    )
    if library.exists():
        from sekretar.voiceprints import Embedder, identify, load_library, relabel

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


def draft_meeting(
    session: Session,
    meeting: db.Meeting,
    client: LlmClient | None = None,
    with_proofread: bool | None = None,
) -> None:
    """Чернова от LLM-а (с мислене — ~20 мин за час запис).

    След нея се пуска корекция, ако е зададен ``SEKRETAR_PROOFREAD_MODEL``.
    """
    from sekretar.draft import draft_protocol

    transcript = transcript_of(meeting)
    glossary = glossary_terms(meeting)
    протокол = draft_protocol(
        client or client_from_env(), transcript, meeting.agenda, meeting.organization.name,
        meeting.date, glossary=glossary or None, присъстващи=meeting.present,
        отсъстващи=meeting.absent,
    )
    add_version(session, meeting, ЧЕРНОВА, протокол,
                warnings=check_protocol(протокол, transcript, glossary=glossary))
    if with_proofread is None:
        with_proofread = bool(os.environ.get("SEKRETAR_PROOFREAD_MODEL"))
    if with_proofread:
        enqueue(session, meeting, КОРЕКЦИЯ)
    else:
        meeting.status = "за преглед"


def _proofread_client() -> LlmClient:
    return OpenAICompatClient(
        base_url=os.environ.get("SEKRETAR_LLM_BASE_URL", "http://127.0.0.1:8888/v1"),
        model=os.environ["SEKRETAR_PROOFREAD_MODEL"],
        api_key=os.environ.get("SEKRETAR_LLM_API_KEY"),
        timeout=float(os.environ.get("SEKRETAR_LLM_TIMEOUT", "3600")),
        temperature=None,
    )


def proofread_meeting(session: Session, meeting: db.Meeting, client: LlmClient | None = None) -> None:
    """Езикова корекция на последната версия; списъкът за преглед се пази с нея."""
    from sekretar.proofread import proofread

    current = latest(meeting)
    if current is None:
        raise ValueError("Няма чернова за корекция.")
    glossary = glossary_terms(meeting)
    after, review = proofread(client or _proofread_client(), Протокол.model_validate(current.data), glossary)
    add_version(session, meeting, КОРЕКЦИЯ, after, review=[r.model_dump() for r in review],
                warnings=check_protocol(after, transcript_of(meeting), glossary=glossary))
    meeting.status = "за преглед"


HANDLERS: dict[str, Handler] = {
    ТРАНСКРИПЦИЯ: transcribe_meeting,
    ЧЕРНОВА: draft_meeting,
    КОРЕКЦИЯ: proofread_meeting,
}
