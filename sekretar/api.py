"""HTTP API (FastAPI) за редактора на секретаря.

Пускане: ``uvicorn sekretar.api:app`` и отделно работник ``python -m sekretar.worker``.

Поток: качване на запис → транскрипция → чернова → (корекция) → редакция
от секретаря (всяка запазена редакция е нова версия) → одобрение. След
одобрение протоколът не се променя.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import quote
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from sekretar import asr_models, attendance, backup, db, export, jobs, recovery, settings, speaker_hints, voice_samples
from sekretar.checks import check_protocol
from sekretar.llm import LlmError
from sekretar.llm.server import ModelServer
from sekretar.protocol_docx import ДанниПротокол, Обхват, protocol_docx
from sekretar.public_version import Избор as ИзборИме
from sekretar.public_version import Име, Имена
from sekretar.redo_speakers import Избор, Промяна
from sekretar.schema import СТЕНОГРАФСКИ, ВидПротокол, Протокол
from sekretar.style import restyle
from sekretar.transcript import Transcript, format_timestamp

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Краткото име става име на файл (гласовите отпечатъци).
_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_SUFFIX_RE = re.compile(r"^\.[A-Za-z0-9]{1,5}$")


class OrganizationIn(BaseModel):
    slug: str
    name: str
    glossary: str = ""
    # При редакция None оставя членовете без промяна.
    members: list[str] | None = None
    # Видът на черновите; при редакция None го оставя без промяна.
    protocol_kind: ВидПротокол | None = None


class OrganizationOut(OrganizationIn):
    id: int
    members: list[str] = []
    protocol_kind: ВидПротокол
    # Имената с гласов отпечатък (самите отпечатъци не се връщат).
    voiceprints: list[str] = []


class JobOut(BaseModel):
    id: int
    kind: str
    status: str
    error: str | None
    progress: dict[str, Any] | None = None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class VersionSummary(BaseModel):
    version: int
    kind: str
    # Носи текста на модела и списъка за преглед (db.ProtocolVersion.source).
    source: bool
    model: str | None = None
    approved: bool
    created_at: datetime


class ReviewedIn(BaseModel):
    done: bool


class CheckedIn(BaseModel):
    warning: str
    done: bool


class AgendaIn(BaseModel):
    agenda: str


class DraftIn(BaseModel):
    """Избор за новата чернова; без поле — както е за заседанието."""

    proofread: bool | None = None
    external_draft: bool | None = None
    external_check: bool | None = None


class ExternalIn(BaseModel):
    """Дали тази задача да отиде към външния модел; без поле — както е за заседанието."""

    external: bool | None = None


class SettingsIn(BaseModel):
    base_url: str
    draft_model: str
    proofread_model: str
    proofread: bool
    asr_device: settings.AsrDevice
    # None — без промяна, празен — маха запазения ключ.
    api_key: str | None = None
    second_listener: bool | None = None
    # None — без промяна, празна — без втора папка.
    backup_dir: str | None = None
    # None — без промяна; празна услуга — без външен модел. Останалото е за избраната услуга.
    external_service: str | None = None
    external_url: str | None = None
    external_key: str | None = None
    external_model: str | None = None


class ServiceOut(BaseModel):
    """Външна услуга и какво е запазено за нея — без ключа."""

    id: str
    name: str
    note: str | None
    url: str | None
    fixed: bool
    key_set: bool
    model: str | None


class SettingsOut(BaseModel):
    """Общите настройки. Ключът никога не се връща — само откъде е."""

    base_url: str
    draft_model: str
    proofread_model: str
    proofread: bool
    asr_device: settings.AsrDevice
    key_source: str | None
    backend: str
    second_listener: bool
    backup_dir: str | None = None
    external_service: str | None = None
    external_name: str | None = None
    external_model: str | None = None
    external_ready: bool = False
    external_services: list[ServiceOut] = []


class BackupOut(BaseModel):
    """Кога са последните копия и какво не е наред."""

    running: bool
    progress: str | None
    local_dir: str
    local_at: datetime | None
    local_checked_at: datetime | None
    local_error: str | None
    count: int
    second_dir: str | None
    second_at: datetime | None
    second_error: str | None
    second_new: bool


class ModelOut(BaseModel):
    id: str
    loaded: bool | None = None


class PublicNameIn(BaseModel):
    """Как излиза едно име във версията за публикуване."""

    име: str = Field(max_length=200)
    избор: ИзборИме | None
    винаги: bool = False


class MeetingOut(BaseModel):
    id: int
    organization: str
    organization_name: str
    date: str
    agenda: list[str]
    present: list[str] | None
    absent: list[str]
    members: list[str] = []
    protocol_kind: ВидПротокол
    status: str
    options: dict[str, Any] | None = None
    details: ДанниПротокол
    created_at: datetime
    jobs: list[JobOut]
    versions: list[VersionSummary]
    # Точките в последната версия; без протокол — в зададения дневен ред, който може да е непълен.
    points: int


class VersionOut(VersionSummary):
    protocol: Протокол
    review: list[dict[str, Any]]
    warnings: list[str]
    checked: list[str]


class SampleOut(BaseModel):
    id: str
    source: str
    seconds: float


class VoiceOut(BaseModel):
    """Човек с гласови проби — без самите отпечатъци."""

    name: str
    samples: list[SampleOut]


class MeetingSampleIn(BaseModel):
    """Проба от откъси на заседание; ``force`` — въпреки предупрежденията."""

    name: str
    meeting_id: int
    spans: list[tuple[float, float]]
    force: bool = False


class PieceOut(BaseModel):
    start: float
    end: float
    text: str


class SuggestionOut(BaseModel):
    """Предположение по разговора: колко места го сочат и до три цитата."""

    name: str
    votes: int
    quotes: list[PieceOut]


class SpeakerOut(BaseModel):
    speaker: str
    seconds: float
    pieces: list[PieceOut]
    suggestion: SuggestionOut | None = None


class SpeakerChangesOut(BaseModel):
    """Предложенията за говорителите; ``ready`` — има сравнение за сегашния транскрипт."""

    ready: bool
    changes: list[Промяна]
    # Говорещи в записа и членове без гласова проба: не могат да бъдат познати, а гласът им може да излезе като чужд.
    without_voice: list[str]


class MentionOut(BaseModel):
    time: float
    text: str


class TraceOut(BaseModel):
    """Какво в записа показва дали човекът е присъствал."""

    name: str
    member: bool
    statements: int
    first: float | None
    present: list[MentionOut]
    absent: list[MentionOut]


def _lines(text: str | None) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _agenda(text: str | None) -> list[str]:
    """Точките от дневния ред. Подточка („2.1. …“) остава към точката си, номерът „2.“ отпада."""
    points: list[str] = []
    for line in _lines(text):
        if points and re.match(r"\d+\.\d", line):
            sub = re.search(r"\d+\.\d", points[-1])
            points[-1] = (points[-1] + "; " if sub else points[-1].rstrip(".:") + ": ") + line.rstrip(";.")
        else:
            points.append(line)
    numbered = [re.match(r"(\d+)[.)]\s+(?=\S)", p) for p in points]
    if points and all(m and int(m[1]) == n for n, m in enumerate(numbered, start=1)):
        points = [p[m.end():] for p, m in zip(points, numbered)]
    return points


def _names(names: list[str]) -> list[str]:
    """Имената без празни редове, излишни интервали и повторения."""
    return list(dict.fromkeys(n for name in names if (n := " ".join(name.split()))))


def _organization_out(org: db.Organization) -> OrganizationOut:
    path = jobs.voiceprints_path(org.slug)
    try:
        voices = list(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else []
    except (OSError, ValueError):  # повредена библиотека не бива да спира страницата
        voices = []
    return OrganizationOut(id=org.id, slug=org.slug, name=org.name, glossary=org.glossary,
                           members=org.members or [], voiceprints=voices,
                           protocol_kind=jobs.protocol_kind(org))


def _meeting_out(m: db.Meeting) -> MeetingOut:
    return MeetingOut(
        id=m.id, organization=m.organization.slug, organization_name=m.organization.name, date=m.date, agenda=m.agenda,
        present=m.present, absent=m.absent, members=m.organization.members or [],
        protocol_kind=jobs.protocol_kind(m.organization), status=m.status, options=m.options,
        details=ДанниПротокол.model_validate(m.details or {}), created_at=m.created_at,
        jobs=[JobOut.model_validate(j, from_attributes=True) for j in m.jobs],
        versions=[VersionSummary.model_validate(v, from_attributes=True) for v in m.versions],
        points=len(m.versions[-1].data["точки"]) if m.versions else len(m.agenda),
    )


def _version_out(v: db.ProtocolVersion) -> VersionOut:
    return VersionOut(
        version=v.version, kind=v.kind, source=v.source, model=v.model, approved=v.approved, created_at=v.created_at,
        protocol=Протокол.model_validate(v.data), review=v.review, warnings=v.warnings,
        checked=v.checked or [],
    )


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def create_app(
    session_factory: sessionmaker | None = None, recordings_dir: str | Path | None = None
) -> FastAPI:
    """Приложението; тестовете подават своя база и папка за записите."""
    factory = session_factory or db.make_session_factory(db.make_engine())
    recordings = Path(recordings_dir or os.environ.get("SEKRETAR_RECORDINGS_DIR", "data/recordings"))

    app = FastAPI(title="Секретар — протоколи от заседания")
    app.state.session_factory = factory
    app.add_middleware(
        CORSMiddleware,
        allow_origins=os.environ.get("SEKRETAR_CORS_ORIGINS", "http://localhost:5173").split(","),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def meeting_or_404(session: Session, meeting_id: int) -> db.Meeting:
        meeting = session.get(db.Meeting, meeting_id)
        if meeting is None:
            raise HTTPException(404, "Няма такова заседание.")
        return meeting

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"state": "ok", "instance": recovery.INSTANCE, "can_restart": recovery.supervised(), "problem": None}

    app.include_router(recovery.router)
    for error in (DBAPIError, sqlite3.DatabaseError):
        app.add_exception_handler(error, recovery.on_database_error)

    # --- Настройки ---------------------------------------------------------

    def current_settings() -> settings.Settings:
        try:
            return settings.load()
        except ValueError as exc:
            raise HTTPException(500, str(exc)) from exc

    @app.get("/settings", response_model=SettingsOut)
    def get_settings() -> SettingsOut:
        return SettingsOut.model_validate(current_settings(), from_attributes=True)

    @app.put("/settings", response_model=SettingsOut)
    def save_settings(body: SettingsIn) -> SettingsOut:
        """Важат за следващите задачи — без рестарт. При нов адрес ключът се въвежда отново."""
        try:
            saved = settings.save(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return SettingsOut.model_validate(saved, from_attributes=True)

    @app.get("/asr-models", response_model=asr_models.Installed)
    def asr_installed() -> asr_models.Installed:
        current_settings()
        return asr_models.installed()

    @app.get("/asr-models/published", response_model=asr_models.Published)
    def asr_published() -> asr_models.Published:
        """Пита Hugging Face за нови версии — само когато потребителят поиска."""
        try:
            return asr_models.published()
        except ValueError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.put("/asr-models/{name}", response_model=asr_models.Installed)
    def choose_asr_model(name: str) -> asr_models.Installed:
        """Изтегля (ако я няма) и избира версия на втория модел за реч."""
        current_settings()
        try:
            return asr_models.choose(name)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.delete("/asr-models", response_model=asr_models.Installed)
    def remove_asr_models(keep: str) -> asr_models.Installed:
        """Изтрива изтеглените версии освен избраната."""
        current_settings()
        try:
            return asr_models.remove_others(keep)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/backup", response_model=BackupOut)
    def get_backup() -> BackupOut:
        current_settings()
        return BackupOut.model_validate(backup.status())

    @app.post("/backup", response_model=BackupOut, status_code=202)
    def make_backup(new_disk: bool = False) -> BackupOut:
        """Копието върви отделно: записите може да се копират с минути."""
        current_settings()
        if backup.running():
            raise HTTPException(409, "Вече се прави копие.")
        threading.Thread(target=backup.run, kwargs={"new_disk": new_disk}, daemon=True).start()
        return BackupOut.model_validate({**backup.status(), "running": True})

    @app.post("/backup/restore", response_model=BackupOut)
    def restore_copy(body: recovery.CopyIn) -> BackupOut:
        """Връща копието. Сегашното състояние първо става ново копие, така че и това е обратимо."""
        archive = recovery.copy_or_404(body.place, body.name)
        try:
            backup.restore_live(archive)
        except (backup.BackupError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        threading.Thread(target=backup.finish_restore, args=(archive,), daemon=True).start()
        return BackupOut.model_validate(backup.status())

    @app.get("/settings/models", response_model=list[ModelOut])
    def list_models(external: bool = False) -> list[ModelOut]:
        """Моделите на сървъра по запазените настройки; служи и за проверка на връзката."""
        current = current_settings()
        if external:
            try:
                return [ModelOut.model_validate(m) for m in current.external_models()]
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            except LlmError as exc:
                raise HTTPException(502, str(exc)) from exc
        server = ModelServer(current.base_url, current.api_key, httpx.Client(timeout=15.0))
        try:
            return [ModelOut(id=m["id"], loaded=m.get("loaded")) for m in server.list()]
        except httpx.ConnectError as exc:
            raise HTTPException(502, f"Няма връзка с {current.base_url} — пуснат ли е Unsloth?") from exc
        except LlmError as exc:
            raise HTTPException(502, str(exc)) from exc
        finally:
            server.close()

    def choose_models(meeting: db.Meeting, **chosen: bool | None) -> None:
        """Изборът за заседанието. Външен модел се приема само изрично и ако е настроен."""
        given = {k: v for k, v in chosen.items() if v is not None}
        if any(v for k, v in given.items() if k.startswith("external_")) and not current_settings().external_ready:
            raise HTTPException(409, "Външният модел не е настроен — изберете услуга, ключ и модел в „Настройки“.")
        before = dict(meeting.options or {})
        if any(v for k, v in given.items() if k.startswith("external_")):
            url = current_settings().external_url
            if before.get("external_to") != url:  # даденото за друга услуга не важи за тази
                before |= {"external_draft": False, "external_check": False}
            given["external_to"] = url
        if given:
            meeting.options = {**before, **given}

    # --- Организации -------------------------------------------------------

    @app.post("/organizations", response_model=OrganizationOut, status_code=201)
    def create_organization(body: OrganizationIn, session: SessionDep) -> OrganizationOut:
        if not _SLUG_RE.fullmatch(body.slug):
            raise HTTPException(422, "Краткото име е от малки латински букви, цифри и тире.")
        if not body.name.strip():
            raise HTTPException(422, "Наименованието е празно.")
        if session.scalar(select(db.Organization).where(db.Organization.slug == body.slug)):
            raise HTTPException(409, f"Организация „{body.slug}“ вече съществува.")
        org = db.Organization(slug=body.slug, name=body.name.strip(), glossary=body.glossary,
                              members=_names(body.members or []), protocol_kind=body.protocol_kind)
        session.add(org)
        session.commit()
        return _organization_out(org)

    @app.get("/organizations", response_model=list[OrganizationOut])
    def list_organizations(session: SessionDep) -> list[OrganizationOut]:
        return [_organization_out(o) for o in session.scalars(select(db.Organization).order_by(db.Organization.id))]

    @app.put("/organizations/{slug}", response_model=OrganizationOut)
    def update_organization(slug: str, body: OrganizationIn, session: SessionDep) -> OrganizationOut:
        org = session.scalar(select(db.Organization).where(db.Organization.slug == slug))
        if org is None:
            raise HTTPException(404, "Няма такава организация.")
        if not body.name.strip():
            raise HTTPException(422, "Наименованието е празно.")
        org.name, org.glossary = body.name.strip(), body.glossary
        if body.members is not None:
            org.members = _names(body.members)
        if body.protocol_kind is not None:
            org.protocol_kind = body.protocol_kind
        session.commit()
        return _organization_out(org)

    # --- Гласови проби -----------------------------------------------------

    def organization_or_404(session: Session, slug: str) -> db.Organization:
        org = session.scalar(select(db.Organization).where(db.Organization.slug == slug))
        if org is None:
            raise HTTPException(404, "Няма такава организация.")
        return org

    def voices_out(slug: str) -> list[VoiceOut]:
        return [VoiceOut(name=name, samples=samples)
                for name, samples in voice_samples.listing(jobs.voiceprints_path(slug)).items()]

    def add_sample(slug: str, name: str, audio: Path, spans: list[tuple[float, float]], source: str,
                   force: bool) -> list[VoiceOut]:
        cleaned = _names([name])
        if not cleaned:
            raise HTTPException(422, "Посочете чий е гласът.")
        try:
            voice_samples.add(jobs.voiceprints_path(slug), cleaned[0], audio, spans, source, force)
        except voice_samples.Doubtful as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return voices_out(slug)

    @app.get("/organizations/{slug}/voices", response_model=list[VoiceOut])
    def list_voices(slug: str, session: SessionDep) -> list[VoiceOut]:
        organization_or_404(session, slug)
        return voices_out(slug)

    @app.post("/organizations/{slug}/voices", response_model=list[VoiceOut], status_code=201)
    def add_voice(
        slug: str,
        session: SessionDep,
        name: Annotated[str, Form()],
        recording: Annotated[UploadFile, File()],
        source: Annotated[str, Form()] = "",
        force: Annotated[bool, Form()] = False,
    ) -> list[VoiceOut]:
        """Проба от микрофон или качен файл. Самият запис не се пази — само отпечатъкът."""
        organization_or_404(session, slug)
        suffix = Path(recording.filename or "").suffix.lower()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / f"проба{suffix if _SUFFIX_RE.match(suffix) else ''}"
            with target.open("wb") as out:
                shutil.copyfileobj(recording.file, out)
            return add_sample(slug, name, target, [], source.strip() or recording.filename or "файл", force)

    @app.post("/organizations/{slug}/voices/from-meeting", response_model=list[VoiceOut], status_code=201)
    def add_voice_from_meeting(slug: str, body: MeetingSampleIn, session: SessionDep) -> list[VoiceOut]:
        organization_or_404(session, slug)
        meeting = meeting_or_404(session, body.meeting_id)
        if meeting.organization.slug != slug:
            raise HTTPException(422, "Заседанието е на друга организация.")
        if not body.spans or any(not 0 <= a < b for a, b in body.spans):
            raise HTTPException(422, "Изберете поне един откъс.")
        path = Path(meeting.recording_path)
        if not path.exists():
            raise HTTPException(404, "Записът липсва на диска.")
        times = ", ".join(format_timestamp(a) for a, _ in sorted(body.spans))
        return add_sample(slug, body.name, path, sorted(body.spans), f"заседание от {meeting.date}, {times}", body.force)

    @app.delete("/organizations/{slug}/voices/{sample_id}", response_model=list[VoiceOut])
    def delete_voice(slug: str, sample_id: str, session: SessionDep) -> list[VoiceOut]:
        organization_or_404(session, slug)
        if not voice_samples.remove(jobs.voiceprints_path(slug), sample_id):
            raise HTTPException(404, "Няма такава проба.")
        return voices_out(slug)

    @app.get("/meetings/{meeting_id}/speakers", response_model=list[SpeakerOut])
    def meeting_speakers(meeting_id: int, session: SessionDep) -> list[SpeakerOut]:
        """Говорителите в транскрипта с откъси за проба и предположение кой е всеки неизвестен глас."""
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None:
            raise HTTPException(404, "Заседанието още няма транскрипт.")
        transcript = jobs.transcript_of(meeting)
        known = _names([*(meeting.organization.members or []), *(meeting.present or [])])
        hints = speaker_hints.suggest(transcript, known)
        result = []
        for speaker, (seconds, pieces) in voice_samples.pieces_by_speaker(transcript).items():
            hint = hints.get(speaker) if speaker.startswith("SPEAKER_") else None
            result.append(SpeakerOut(
                speaker=speaker, seconds=round(seconds),
                pieces=[PieceOut(start=p.начало, end=p.край, text=p.текст) for p in pieces],
                suggestion=hint and SuggestionOut(name=hint.име, votes=len(hint.цитати), quotes=[
                    PieceOut(start=q.секунда, end=q.секунда + 8, text=q.текст) for q in hint.цитати[:3]]),
            ))
        return result

    @app.get("/meetings/{meeting_id}/attendance", response_model=list[TraceOut])
    def meeting_attendance(meeting_id: int, session: SessionDep) -> list[TraceOut]:
        """Следи за присъствието: първо членовете, после другите, които говорят. Нищо не записва."""
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None:
            raise HTTPException(404, "Заседанието още няма транскрипт.")
        transcript = jobs.transcript_of(meeting)
        members = _names(meeting.organization.members or [])
        voices = [t.speaker for t in transcript.turns if t.text.strip() and not t.speaker.startswith("SPEAKER_")]
        return [
            TraceOut(
                name=s.име, member=s.име in members, statements=s.изказвания, first=s.говори_от,
                present=[MentionOut(time=q.секунда, text=q.текст) for q in s.присъства[:3]],
                absent=[MentionOut(time=q.секунда, text=q.текст) for q in s.отсъства[:3]],
            )
            for s in attendance.traces(transcript, [*members, *voices])
        ]

    # --- Заседания ---------------------------------------------------------

    @app.post("/meetings", response_model=MeetingOut, status_code=201)
    def create_meeting(
        session: SessionDep,
        organization: Annotated[str, Form()],
        date: Annotated[str, Form(description="ГГГГ-ММ-ДД")],
        recording: Annotated[UploadFile, File()],
        agenda: Annotated[str, Form(description="по една точка на ред; празен — точките ги определя моделът")] = "",
        present: Annotated[str | None, Form(description="по едно име на ред")] = None,
        absent: Annotated[str | None, Form()] = None,
        transcript: Annotated[UploadFile | None, File(description="готов транскрипт — без ASR")] = None,
        proofread: Annotated[bool | None, Form(description="проверка с втори модел след черновата")] = None,
        asr_device: Annotated[settings.AsrDevice | None, Form()] = None,
        external_draft: Annotated[bool | None, Form(description="черновата с външния модел")] = None,
        external_check: Annotated[bool | None, Form(description="проверката с външния модел")] = None,
    ) -> MeetingOut:
        org = session.scalar(select(db.Organization).where(db.Organization.slug == organization))
        if org is None:
            raise HTTPException(404, f"Няма организация „{organization}“.")
        if not _DATE_RE.match(date):
            raise HTTPException(422, "Датата трябва да е във формат ГГГГ-ММ-ДД.")
        points = _agenda(agenda)
        transcript_data: dict[str, Any] | None = None
        if transcript is not None:
            try:
                transcript_data = Transcript.model_validate_json(transcript.file.read()).model_dump(mode="json")
            except ValidationError as exc:
                raise HTTPException(422, f"Транскриптът не е валиден: {exc}") from exc

        chosen = {"proofread": proofread, "asr_device": asr_device}
        meeting = db.Meeting(organization=org, date=date, agenda=points,
                             options={k: v for k, v in chosen.items() if v is not None},
                             present=_lines(present) or None, absent=_lines(absent), recording_path="")
        choose_models(meeting, external_draft=external_draft, external_check=external_check)
        session.add(meeting)
        session.flush()
        suffix = Path(recording.filename or "").suffix.lower()
        # След връщане на по-старо копие номерът може да е бил на друго заседание — записът му се пази.
        folder, again = recordings / str(meeting.id), 2
        while folder.is_dir() and any(folder.iterdir()):
            folder, again = recordings / f"{meeting.id}-{again}", again + 1
        target = folder / f"запис{suffix if _SUFFIX_RE.match(suffix) else ''}"
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            shutil.copyfileobj(recording.file, out)
        meeting.recording_path = str(target)

        if transcript_data is not None:
            jobs.save_transcript(session, meeting, transcript_data)
            jobs.enqueue(session, meeting, jobs.ЧЕРНОВА)
        else:
            jobs.enqueue(session, meeting, jobs.ТРАНСКРИПЦИЯ)
        session.commit()
        session.refresh(meeting)
        return _meeting_out(meeting)

    @app.get("/meetings", response_model=list[MeetingOut])
    def list_meetings(session: SessionDep) -> list[MeetingOut]:
        meetings = session.scalars(select(db.Meeting).order_by(db.Meeting.id.desc()))
        return [_meeting_out(m) for m in meetings]

    @app.get("/meetings/{meeting_id}", response_model=MeetingOut)
    def get_meeting(meeting_id: int, session: SessionDep) -> MeetingOut:
        return _meeting_out(meeting_or_404(session, meeting_id))

    @app.get("/meetings/{meeting_id}/recording")
    def get_recording(meeting_id: int, session: SessionDep) -> FileResponse:
        """Записът за плейъра (поддържа Range — превъртане до дума)."""
        path = Path(meeting_or_404(session, meeting_id).recording_path)
        if not path.exists():
            raise HTTPException(404, "Записът липсва на диска.")
        return FileResponse(path)

    @app.get("/meetings/{meeting_id}/transcript")
    def get_transcript(meeting_id: int, session: SessionDep) -> dict[str, Any]:
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None:
            raise HTTPException(404, "Заседанието още няма транскрипт.")
        # Един вид за плейъра: „word“ вместо „w“ на bgmasr, етикети SPEAKER_XX вместо номера.
        transcript = Transcript.model_validate(meeting.transcript.data).model_dump(mode="json")
        return {
            "transcript": transcript,
            "identification": meeting.transcript.identification,
            "edited_at": meeting.transcript.edited_at,
        }

    @app.put("/meetings/{meeting_id}/transcript")
    def save_transcript(meeting_id: int, body: Transcript, session: SessionDep) -> dict[str, Any]:
        """Поправки на секретаря в текста и говорителите. Първият изход на ASR се пази."""
        meeting = meeting_or_404(session, meeting_id)
        stored = meeting.transcript
        if stored is None:
            raise HTTPException(404, "Заседанието още няма транскрипт.")
        if any(v.approved for v in meeting.versions):
            raise HTTPException(409, "Протоколът е одобрен — транскриптът не може да се променя.")
        if stored.original is None:
            stored.original = stored.data
        stored.data = body.model_dump(mode="json")
        stored.edited_at = datetime.now(UTC)
        session.commit()
        return get_transcript(meeting_id, session)

    @app.get("/meetings/{meeting_id}/transcript/download")
    def download_transcript(meeting_id: int, session: SessionDep, format: str = "docx") -> Response:
        """Транскриптът като файл: ``?format=docx|txt|srt``."""
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None:
            raise HTTPException(404, "Заседанието още няма транскрипт.")
        if format not in export.FORMATS:
            raise HTTPException(422, f"Форматът трябва да е един от: {', '.join(export.FORMATS)}.")
        title = f"Транскрипт — {meeting.organization.name}, заседание от {meeting.date}"
        content = export.transcript_file(jobs.transcript_of(meeting), format, title)
        filename = f"транскрипт-{meeting.date}.{format}"
        return Response(content, media_type=export.FORMATS[format], headers={
            "Content-Disposition": f"attachment; filename=\"transcript-{meeting.date}.{format}\"; "
                                   f"filename*=UTF-8''{quote(filename)}",
        })

    @app.post("/meetings/{meeting_id}/draft", response_model=JobOut, status_code=202)
    def redraft(meeting_id: int, session: SessionDep, body: DraftIn | None = None) -> db.Job:
        """Нова чернова от LLM-а (например след поправка на речника)."""
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None:
            raise HTTPException(409, "Заседанието още няма транскрипт.")
        if any(v.approved for v in meeting.versions):
            raise HTTPException(409, "Протоколът е одобрен.")
        if body is not None:
            choose_models(meeting, **body.model_dump())
        job = jobs.enqueue(session, meeting, jobs.ЧЕРНОВА)
        session.commit()
        return job

    @app.post("/meetings/{meeting_id}/second-opinion", response_model=JobOut, status_code=202)
    def ask_second_opinion(meeting_id: int, session: SessionDep, body: ExternalIn | None = None) -> db.Job:
        """Второ мнение за точките и решенията на готов протокол; текстът не се променя."""
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None or not meeting.versions:
            raise HTTPException(409, "Второ мнение се иска за готов протокол с транскрипт.")
        if any(v.approved for v in meeting.versions):
            raise HTTPException(409, "Протоколът е одобрен.")
        if any(j.status in ("чака", "работи") for j in meeting.jobs):
            raise HTTPException(409, "Има незавършена задача за това заседание.")
        choose_models(meeting, external_check=body.external if body else None)
        job = jobs.enqueue(session, meeting, jobs.ВТОРО_МНЕНИЕ)
        session.commit()
        return job

    @app.put("/meetings/{meeting_id}/agenda", response_model=MeetingOut)
    def save_agenda(meeting_id: int, body: AgendaIn, session: SessionDep) -> MeetingOut:
        """Дневният ред, въведен след създаването. Готовият протокол не се променя."""
        meeting = meeting_or_404(session, meeting_id)
        if any(v.approved for v in meeting.versions):
            raise HTTPException(409, "Протоколът е одобрен.")
        if any(j.status in ("чака", "работи") for j in meeting.jobs):
            raise HTTPException(409, "Има незавършена задача за това заседание.")
        meeting.agenda = _agenda(body.agenda)
        session.commit()
        return _meeting_out(meeting)

    @app.post("/meetings/{meeting_id}/points", response_model=JobOut, status_code=202)
    def redo_points(meeting_id: int, session: SessionDep, body: ExternalIn | None = None) -> db.Job:
        """Определя точките наново — нова редакция със същите изказвания и решения."""
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None or not meeting.versions:
            raise HTTPException(409, "Точките се определят на готов протокол с транскрипт.")
        if meeting.versions[-1].data.get("вид") != СТЕНОГРАФСКИ:
            raise HTTPException(409, "Точките се определят наново само на стенографски протокол; за резюме направете нова чернова.")
        if any(v.approved for v in meeting.versions):
            raise HTTPException(409, "Протоколът е одобрен.")
        if any(j.status in ("чака", "работи") for j in meeting.jobs):
            raise HTTPException(409, "Има незавършена задача за това заседание.")
        choose_models(meeting, external_draft=body.external if body else None)
        job = jobs.enqueue(session, meeting, jobs.ТОЧКИ)
        session.commit()
        return job

    def can_change_speakers(meeting: db.Meeting) -> None:
        if meeting.transcript is None or not meeting.versions:
            raise HTTPException(409, "Говорителите се определят наново на готов протокол с транскрипт.")
        if any(v.approved for v in meeting.versions):
            raise HTTPException(409, "Протоколът е одобрен.")
        if any(j.status in ("чака", "работи") for j in meeting.jobs):
            raise HTTPException(409, "Има незавършена задача за това заседание.")

    @app.get("/meetings/{meeting_id}/speakers/changes", response_model=SpeakerChangesOut)
    def speaker_changes(meeting_id: int, session: SessionDep) -> SpeakerChangesOut:
        meeting = meeting_or_404(session, meeting_id)
        if meeting.transcript is None:
            raise HTTPException(404, "Заседанието още няма транскрипт.")
        found = jobs.speaker_changes(meeting)
        known = voice_samples.listing(jobs.voiceprints_path(meeting.organization.slug))
        speakers = dict.fromkeys([*(t.speaker for t in jobs.transcript_of(meeting).turns if t.text.strip()),
                                  *(meeting.organization.members or [])])
        return SpeakerChangesOut(ready=found is not None, changes=found or [],
                                 without_voice=[s for s in speakers if s not in known and not s.startswith("SPEAKER_")])

    @app.post("/meetings/{meeting_id}/speakers/identify", response_model=JobOut, status_code=202)
    def identify_speakers(meeting_id: int, session: SessionDep) -> db.Job:
        """Сравнява гласовете с пробите; нищо не сменя."""
        meeting = meeting_or_404(session, meeting_id)
        can_change_speakers(meeting)
        if not voice_samples.listing(jobs.voiceprints_path(meeting.organization.slug)):
            raise HTTPException(409, "Организацията няма гласови проби — добавете ги от страницата „Организации“.")
        if not Path(meeting.recording_path).exists():
            raise HTTPException(404, "Записът липсва на диска.")
        job = jobs.enqueue(session, meeting, jobs.ГОВОРИТЕЛИ)
        session.commit()
        return job

    @app.post("/meetings/{meeting_id}/speakers/apply", response_model=MeetingOut)
    def apply_speakers(meeting_id: int, body: list[Избор], session: SessionDep) -> MeetingOut:
        """Приетите предложения — в транскрипта и в нова редакция."""
        meeting = meeting_or_404(session, meeting_id)
        can_change_speakers(meeting)
        try:
            jobs.apply_speakers(session, meeting, body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        session.commit()
        session.refresh(meeting)
        return _meeting_out(meeting)

    # --- Протокол ----------------------------------------------------------

    @app.get("/meetings/{meeting_id}/protocol", response_model=VersionOut)
    def get_protocol(meeting_id: int, session: SessionDep, version: int | None = None) -> VersionOut:
        """Последната версия или ``?version=N``."""
        meeting = meeting_or_404(session, meeting_id)
        found = [v for v in meeting.versions if version is None or v.version == version]
        if not found:
            raise HTTPException(404, "Няма такава версия на протокола.")
        return _version_out(found[-1])

    @app.put("/meetings/{meeting_id}/details", response_model=ДанниПротокол)
    def save_details(meeting_id: int, body: ДанниПротокол, session: SessionDep) -> ДанниПротокол:
        """Номер, часове и подписи за изтегления протокол. Самият протокол не се променя."""
        meeting_or_404(session, meeting_id).details = body.model_dump()
        session.commit()
        return body

    def _public(meeting: db.Meeting, protocol: Протокол) -> Имена:
        details = ДанниПротокол.model_validate(meeting.details or {})
        full = [*(meeting.organization.members or []), *protocol.присъстващи, *protocol.отсъстващи,
                details.председател, details.секретар]
        return Имена(protocol, full, meeting.public_names, meeting.organization.public_names)

    def _chosen_version(meeting: db.Meeting, version: int | None) -> db.ProtocolVersion:
        found = [v for v in meeting.versions if version is None or v.version == version]
        if not found:
            raise HTTPException(404, "Няма такава версия на протокола.")
        return found[-1]

    @app.get("/meetings/{meeting_id}/protocol/names", response_model=list[Име])
    def public_names(meeting_id: int, session: SessionDep, version: int | None = None) -> list[Име]:
        """Имената извън органа и как излизат във версията за публикуване."""
        meeting = meeting_or_404(session, meeting_id)
        return _public(meeting, Протокол.model_validate(_chosen_version(meeting, version).data)).списък()

    @app.put("/meetings/{meeting_id}/protocol/names", response_model=list[Име])
    def choose_public_name(meeting_id: int, body: PublicNameIn, session: SessionDep, version: int | None = None) -> list[Име]:
        """Изборът за едно име: за това заседание или за всички; ``избор=null`` връща по подразбиране."""
        meeting = meeting_or_404(session, meeting_id)
        name = " ".join(body.име.split())
        if not name:
            raise HTTPException(422, "Въведете име.")
        for owner, mine in ((meeting, not body.винаги), (meeting.organization, body.винаги)):
            # Нов речник: промяна вътре в стария не се записва.
            choices = {k: v for k, v in (owner.public_names or {}).items() if k != name}
            if mine and body.избор:
                choices[name] = body.избор
            owner.public_names = choices or None
        session.commit()
        return public_names(meeting_id, session, version)

    @app.get("/meetings/{meeting_id}/protocol/download")
    def download_protocol(meeting_id: int, session: SessionDep, version: int | None = None,
                          scope: Обхват = "пълен", public: bool = False) -> Response:
        """Записаната версия като Word: ``?scope=пълен|решения``. Неодобрената е с надпис „ПРОЕКТ“.

        С ``?public=true`` хората извън органа са с инициали; записаното не се променя.
        """
        meeting = meeting_or_404(session, meeting_id)
        chosen = _chosen_version(meeting, version)
        details = ДанниПротокол.model_validate(meeting.details or {})
        protocol = Протокол.model_validate(chosen.data)
        if public:
            protocol = _public(meeting, protocol).приложи()
        content = protocol_docx(protocol, details, scope, chosen.approved)
        name = "протокол" + (f"-{re.sub(r'[^0-9A-Za-zА-Яа-я]+', '-', details.номер)}" if details.номер else "")
        filename = f"{name}-{meeting.date}{'-решения' if scope == 'решения' else ''}{'-за-публикуване' if public else ''}{'' if chosen.approved else '-проект'}.docx"
        return Response(content, media_type=export.FORMATS["docx"], headers={
            "Content-Disposition": f"attachment; filename=\"protocol-{meeting.date}.docx\"; "
                                   f"filename*=UTF-8''{quote(filename)}",
        })

    @app.put("/meetings/{meeting_id}/protocol", response_model=VersionOut)
    def save_protocol(meeting_id: int, body: Протокол, session: SessionDep, base: int | None = None,
                      saved_at: datetime | None = None) -> VersionOut:
        """Запазва редакцията на секретаря и пуска проверките отново.

        С ``?base=N&saved_at=…`` (отворената версия) презаписва последната редакция;
        без тях прави нова — вж. :func:`sekretar.jobs.save_edit`.
        """
        meeting = meeting_or_404(session, meeting_id)
        warnings: list[str] = []
        if meeting.transcript is not None:
            warnings = check_protocol(body, jobs.transcript_of(meeting), glossary=jobs.glossary_terms(meeting),
                                      machine=jobs.machine_draft(meeting))
        try:
            version = jobs.save_edit(session, meeting, body, warnings, base, saved_at)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        meeting.status = "за преглед"
        session.commit()
        return _version_out(version)

    @app.delete("/meetings/{meeting_id}/protocol/{version}", response_model=MeetingOut)
    def delete_version(meeting_id: int, version: int, session: SessionDep) -> MeetingOut:
        """Изтрива чернова или редакция; последната останала и одобреното не се трият."""
        meeting = meeting_or_404(session, meeting_id)
        found = next((v for v in meeting.versions if v.version == version), None)
        if found is None:
            raise HTTPException(404, "Няма такава версия на протокола.")
        try:
            jobs.delete_version(session, meeting, found)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        session.commit()
        session.refresh(meeting)
        return _meeting_out(meeting)

    @app.put("/meetings/{meeting_id}/protocol/{version}/review/{index}")
    def mark_reviewed(meeting_id: int, version: int, index: int, body: ReviewedIn,
                      session: SessionDep) -> dict[str, Any]:
        """Отбелязва място от списъка за преглед като проверено. Протоколът не се променя."""
        meeting = meeting_or_404(session, meeting_id)
        found = next((v for v in meeting.versions if v.version == version), None)
        if found is None or not 0 <= index < len(found.review):
            raise HTTPException(404, "Няма такова място за преглед.")
        found.review = [{**r, "прегледано": body.done} if i == index else r for i, r in enumerate(found.review)]
        session.commit()
        return found.review[index]

    @app.put("/meetings/{meeting_id}/protocol/{version}/checked", response_model=list[str])
    def mark_checked(meeting_id: int, version: int, body: CheckedIn, session: SessionDep) -> list[str]:
        """Отбелязва предупреждение като проверено. Протоколът не се променя."""
        meeting = meeting_or_404(session, meeting_id)
        found = next((v for v in meeting.versions if v.version == version), None)
        if found is None or body.warning not in found.warnings:
            raise HTTPException(404, "Няма такава забележка в тази версия — опреснете страницата.")
        others = [w for w in found.checked or [] if w != body.warning]
        found.checked = [*others, body.warning] if body.done else others
        session.commit()
        return found.checked

    @app.post("/meetings/{meeting_id}/protocol/restyle", response_model=Протокол)
    def restyle_protocol(meeting_id: int, body: Протокол, session: SessionDep) -> Протокол:
        """Оформя съкращенията и бройките, без да записва — секретарят преглежда и запазва."""
        meeting = meeting_or_404(session, meeting_id)
        return restyle(body, jobs.transcript_of(meeting) if meeting.transcript else None)

    @app.post("/meetings/{meeting_id}/protocol/{version}/approve", response_model=VersionOut)
    def approve(meeting_id: int, version: int, session: SessionDep) -> VersionOut:
        """Одобрява версия — само последната, за да не се загуби по-нова редакция."""
        meeting = meeting_or_404(session, meeting_id)
        current = jobs.latest(meeting)
        if current is None or current.version != version:
            raise HTTPException(409, "Може да се одобри само последната версия на протокола.")
        if current.approved:
            raise HTTPException(409, "Тази версия вече е одобрена.")
        if any(j.status in ("чака", "работи") for j in meeting.jobs):
            raise HTTPException(409, "Има незавършена задача за това заседание.")
        current.approved = True
        current.approved_at = datetime.now(UTC)
        meeting.status = "одобрен"
        session.commit()
        return _version_out(current)

    # --- Задачи ------------------------------------------------------------

    @app.post("/jobs/{job_id}/retry", response_model=JobOut, status_code=202)
    def retry(job_id: int, session: SessionDep) -> db.Job:
        job = session.get(db.Job, job_id)
        if job is None:
            raise HTTPException(404, "Няма такава задача.")
        if job.status != "грешка":
            raise HTTPException(409, "Повтарят се само задачи с грешка (и само веднъж).")
        job.status = "повторена"
        new = jobs.enqueue(session, job.meeting, job.kind)
        session.commit()
        return new

    return app


def __getattr__(name: str) -> FastAPI:
    # ``uvicorn sekretar.api:app`` — приложението се създава при първо поискване,
    # за да не отваря база при импорт (тестовете ползват create_app).
    if name == "app":
        problem = recovery.diagnose()
        if problem is not None:
            print(f"{problem.text} ({problem.details}) Пускам режима за възстановяване.", flush=True)
        globals()["app"] = application = recovery.recovery_app(problem) if problem else create_app()
        return application
    raise AttributeError(name)
