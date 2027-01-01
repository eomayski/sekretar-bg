"""База данни (стъпка 7): заседания, транскрипти, версии на протокола, задачи.

PostgreSQL в работа (``SEKRETAR_DATABASE_URL=postgresql+psycopg://...``),
SQLite по подразбиране и в тестовете. Транскриптът и протоколът се пазят
като JSON — схемата им е в :mod:`sekretar.transcript` и :mod:`sekretar.schema`.

Протоколът е версиониран: всяка чернова, корекция и редакция е отделен ред. Промените на
секретаря се записват върху последната редакция, докато не поиска нова.
Одобрената версия не се променя — протоколът е документ с правна сила.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, UniqueConstraint, create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.types import TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

DEFAULT_URL = "sqlite:///data/sekretar.db"


def _now() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Време в UTC. SQLite губи часовата зона — без нея браузърът чете часа като местен."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON, datetime: UTCDateTime}


class Organization(Base):
    """Организация (орган) с речника си. Отпечатъците са в ``data/voiceprints/<slug>.json``."""

    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    glossary: Mapped[str] = mapped_column(Text, default="")
    # Имената на членовете — за кворума, речника и подсказките в редактора.
    members: Mapped[list[Any] | None] = mapped_column(default=None)
    # „резюме“ или „стенографски“; None — резюме (организации отпреди избора).
    protocol_kind: Mapped[str | None] = mapped_column(String(16), default=None)
    # Версията за публикуване: име → „пълно“/„съкрати“ за всички заседания.
    public_names: Mapped[dict[str, Any] | None] = mapped_column(default=None)

    meetings: Mapped[list[Meeting]] = relationship(back_populates="organization")


class Meeting(Base):
    """Едно заседание: запис, дневен ред, присъствие и състояние в pipeline-а."""

    __tablename__ = "meetings"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    date: Mapped[str] = mapped_column(String(10))
    agenda: Mapped[list[Any]] = mapped_column(default=list)
    present: Mapped[list[Any] | None] = mapped_column(default=None)
    absent: Mapped[list[Any]] = mapped_column(default=list)
    recording_path: Mapped[str] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(32), default="качен")
    # Изборът за това заседание: proofread, asr_device. Липсващото е по общите настройки.
    options: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    # За изтегления протокол: номер, часове, кой подписва (protocol_docx.ДанниПротокол).
    details: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    # Като Organization.public_names, но само за това заседание.
    public_names: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=_now)

    organization: Mapped[Organization] = relationship(back_populates="meetings")
    transcript: Mapped[Transcript | None] = relationship(back_populates="meeting")
    versions: Mapped[list[ProtocolVersion]] = relationship(
        back_populates="meeting", order_by="ProtocolVersion.version"
    )
    jobs: Mapped[list[Job]] = relationship(back_populates="meeting", order_by="Job.id")


class Transcript(Base):
    """Транскриптът на заседанието (bgmasr + речник + имена от отпечатъците)."""

    __tablename__ = "transcripts"

    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id"), unique=True)
    data: Mapped[dict[str, Any]] = mapped_column()
    # По едно разпознаване на изказване: клъстер, име или None, прилика, разлика.
    identification: Mapped[list[Any]] = mapped_column(default=list)
    # Думите, чути от втория модел за реч (second_listener); None — не е пускан.
    second: Mapped[list[Any] | None] = mapped_column(default=None)
    # Изходът на ASR преди първата ръчна поправка (за оценка на разпознаването).
    original: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    edited_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=_now)

    meeting: Mapped[Meeting] = relationship(back_populates="transcript")


class ProtocolVersion(Base):
    """Версия на протокола: „чернова“, „корекция“ (езикова), „редакция“ (човек)."""

    __tablename__ = "protocol_versions"
    __table_args__ = (UniqueConstraint("meeting_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id"))
    version: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column()
    # Списъкът от езиковата корекция (ЗаПреглед) и предупрежденията от checks.
    review: Mapped[list[Any]] = mapped_column(default=list)
    warnings: Mapped[list[Any]] = mapped_column(default=list)
    # Предупрежденията (с текста им), които секретарят е отбелязал като проверени.
    checked: Mapped[list[Any] | None] = mapped_column(default=None)
    # Моделът, който е написал версията; None за редакция на човек и за стари версии.
    model: Mapped[str | None] = mapped_column(String(255), default=None)
    # За редакция, чиято чернова е изтрита: текстът на модела, с който се сравнява (jobs.delete_version).
    machine: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    approved: Mapped[bool] = mapped_column(default=False)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    # За редакция — последният запис.
    created_at: Mapped[datetime] = mapped_column(default=_now)

    meeting: Mapped[Meeting] = relationship(back_populates="versions")

    @property
    def source(self) -> bool:
        """Писана от модел или редакция, наследила изтритата си чернова."""
        return self.kind != "редакция" or self.machine is not None


class Job(Base):
    """Задача за работника: „транскрипция“, „чернова“, „корекция“ или „второ мнение“."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id"))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="чака")
    error: Mapped[str | None] = mapped_column(Text, default=None)
    # Напредък докато работи: етап, токени, очаквани токени, опит (вж. jobs.report_progress).
    progress: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=_now)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)

    meeting: Mapped[Meeting] = relationship(back_populates="jobs")


def make_engine(url: str | None = None) -> Engine:
    """Engine по ``url`` или ``SEKRETAR_DATABASE_URL``; създава таблиците."""
    url = url or os.environ.get("SEKRETAR_DATABASE_URL", DEFAULT_URL)
    if url.startswith("sqlite:///") and not url.startswith("sqlite:///:memory:"):
        os.makedirs(os.path.dirname(url.removeprefix("sqlite:///")) or ".", exist_ok=True)
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        # API-то и работникът са отделни процеси/нишки.
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    return engine


def _add_missing_columns(engine: Engine) -> None:
    """Добавя нови колони без стойност по подразбиране към съществуващи таблици.

    Не е миграционна система — само за добавени nullable колони.
    """
    existing = inspect(engine)
    with engine.begin() as connection:
        for table in Base.metadata.sorted_tables:
            have = {c["name"] for c in existing.get_columns(table.name)}
            for column in table.columns:
                if column.name not in have and column.nullable:
                    kind = column.type.compile(dialect=engine.dialect)
                    connection.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {column.name} {kind}'))


def make_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(engine, expire_on_commit=False)
