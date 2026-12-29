"""Режим за възстановяване: какво се предлага, когато базата не може да се ползва.

При пускане базата се проверява (:func:`diagnose`). Ако има проблем, вместо
приложението тръгва :func:`recovery_app` — само с това, което има смисъл за
проблема: рестартиране, връщане на копие или нова празна база. Заета база или
пълен диск не се лекуват с нулиране, затова там то не се предлага. Нищо не се
трие: сегашните файлове отиват в ``data/backup/преди-…``.

Проблем по време на работа (:func:`from_error`) предлага само рестартиране:
чак тогава базата се проверява докрай.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError, DataError, IntegrityError, ProgrammingError

from sekretar import backup, db

# С този код API-то казва на ``sekretar.run`` да пусне услугите наново.
RESTART_CODE = 75
INSTANCE = uuid.uuid4().hex

Действие = Literal["рестарт", "копие", "нулиране"]


class Problem(BaseModel):
    kind: Literal["повредена", "липсва", "заета", "диск", "връзка", "друга"]
    text: str
    details: str = ""
    actions: list[Действие]


_KNOWN: list[tuple[tuple[str, ...], str, str, list[Действие]]] = [
    (("malformed", "not a database", "corrupt"), "повредена",
     "Файлът на базата данни е повреден и не може да се чете.", ["копие", "нулиране", "рестарт"]),
    (("locked", "busy"), "заета",
     "Базата данни е заета от друга програма. Затворете програмите, които може да я ползват, и рестартирайте. "
     "Данните не са повредени.", ["рестарт"]),
    (("disk is full",), "диск",
     "Дискът е пълен и базата не може да се записва. Освободете място и рестартирайте. Не е нужно да връщате копие.",
     ["рестарт"]),
    (("readonly",), "диск",
     "Във файла на базата не може да се пише. Проверете дали не е само за четене и рестартирайте.", ["рестарт"]),
    (("unable to open",), "диск",
     "Файлът на базата не може да се отвори. Проверете дали дискът е включен и дали имате права за папката.",
     ["рестарт"]),
    (("disk i/o",), "диск",
     "Дискът даде грешка при четене или запис. Рестартирайте; ако се повтори, дискът може да се разваля — "
     "първо запазете резервните копия на друго място.", ["рестарт", "копие"]),
]


def classify(exc: BaseException) -> Problem:
    """Видът на проблема според съобщението на SQLite."""
    details = str(getattr(exc, "orig", None) or exc)
    for words, kind, text, actions in _KNOWN:
        if any(w in details.lower() for w in words):
            return Problem(kind=kind, text=text, details=details, actions=actions)
    return Problem(kind="друга", details=details, actions=["рестарт", "копие", "нулиране"],
                   text="Базата данни не може да се отвори от тази версия на приложението.")


def diagnose() -> Problem | None:
    """Проверява базата преди работа; None — всичко е наред или е първо пускане."""
    url = os.environ.get("SEKRETAR_DATABASE_URL", db.DEFAULT_URL)
    if not url.startswith("sqlite:///"):
        try:
            db.make_engine(url).dispose()
        except DBAPIError as exc:
            return Problem(kind="връзка", details=str(exc.orig), actions=["рестарт"],
                           text="Няма връзка със сървъра на базата данни. Пуснете го и рестартирайте приложението.")
        return None
    path = Path(url.removeprefix("sqlite:///"))
    if not path.exists() or (path.is_file() and path.stat().st_size == 0):
        recordings = backup._recordings()
        used = backup.listing() or (recordings.is_dir() and any(recordings.iterdir()))
        if not used:
            return None
        # Без това би се създала празна база и загубата би останала незабелязана.
        return Problem(kind="липсва", details=str(path.resolve()), actions=["копие", "нулиране", "рестарт"],
                       text="Файлът на базата данни липсва, а приложението вече е ползвано. "
                            "Ако сте го преместили, върнете го на мястото му и рестартирайте.")
    try:
        with closing(backup._connect(path)) as connection:
            connection.execute("PRAGMA busy_timeout = 5000")
            found = connection.execute("PRAGMA quick_check(5)").fetchall()
        if found != [("ok",)]:
            return classify(sqlite3.DatabaseError("malformed: " + "; ".join(str(row[0]) for row in found)))
        db.make_engine(url).dispose()
    except (sqlite3.Error, DBAPIError, OSError) as exc:
        return classify(exc)
    return None


def from_error(exc: Exception) -> Problem | None:
    """Проблем с базата по време на работа; None — обикновена грешка в програмата или данните."""
    if isinstance(exc, (IntegrityError, ProgrammingError, DataError)):
        return None
    problem = classify(exc)
    if problem.kind == "повредена":
        problem.text = "Базата данни изглежда повредена. След рестартиране ще бъде проверена и ако трябва, ще се предложи копие."
    elif problem.kind == "друга":
        problem.text = "Базата данни даде неочаквана грешка. След рестартиране ще бъде проверена."
    problem.actions = ["рестарт"]
    return problem


async def on_database_error(request: Request, exc: Exception) -> JSONResponse:
    problem = from_error(exc)
    if problem is None:
        raise exc
    if problem.kind == "заета":  # най-често минава само
        return JSONResponse({"detail": "Базата данни е заета. Опитайте пак след малко."}, 503)
    return JSONResponse({"detail": problem.text, "recovery": problem.model_dump()}, 503)


# --- Общо за приложението и режима за възстановяване -------------------------


class CopyIn(BaseModel):
    place: Literal["local", "second"]
    name: str


class CopyOut(CopyIn):
    at: datetime
    size: int


class CopyMeeting(BaseModel):
    version: int | None
    saved_at: datetime | None
    approved: bool


class CompareOut(BaseModel):
    """Едно заседание в копието и сега; None — няма го."""

    date: str
    organization: str
    copy_: CopyMeeting | None = Field(alias="copy")
    now: CopyMeeting | None


class RestartIn(BaseModel):
    # Прекъсва и започнатата задача.
    force: bool = False


class ResetIn(BaseModel):
    confirm: Literal["нулирай"]


class DoneOut(BaseModel):
    restarting: bool
    missing_recordings: list[str] = []


def supervised() -> bool:
    """Пуснато ли е от ``sekretar.run``, който може да го рестартира."""
    return os.environ.get("SEKRETAR_SUPERVISED") == "1"


def restart_soon() -> bool:
    """Спира процеса, след като отговорът е изпратен."""
    if supervised():
        threading.Timer(0.5, os._exit, [RESTART_CODE]).start()
    return supervised()


def copy_or_404(place: str, name: str) -> Path:
    try:
        return backup.find(place, name)
    except backup.BackupError as exc:
        raise HTTPException(404, str(exc)) from exc


router = APIRouter()


@router.get("/backup/copies", response_model=list[CopyOut])
def list_copies() -> list[CopyOut]:
    return [CopyOut(**row) for row in backup.listing()]


@router.get("/backup/copies/{place}/{name}", response_model=list[CompareOut])
def compare_copy(place: str, name: str) -> list[CompareOut]:
    """Какво ще се промени, ако се върне това копие."""
    try:
        return [CompareOut(**row) for row in backup.compare(copy_or_404(place, name))]
    except backup.BackupError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/restart", response_model=DoneOut, status_code=202)
def restart(body: RestartIn) -> DoneOut:
    if not supervised():
        raise HTTPException(409, "Приложението е пуснато ръчно. Спрете го с Ctrl+C в прозореца му и го пуснете пак.")
    if backup.running():
        raise HTTPException(409, "В момента се прави копие. Изчакайте да завърши.")
    try:
        busy = backup._busy()
    except (sqlite3.Error, backup.BackupError):
        busy = False
    if busy and not body.force:
        raise HTTPException(423, "Има задача, която работи или чака. Рестартирането ще прекъсне работещата.")
    return DoneOut(restarting=restart_soon())


def recovery_app(problem: Problem) -> FastAPI:
    """Вместо приложението: само състоянието и предложените действия."""
    app = FastAPI(title="Секретар — режим за възстановяване")

    def allowed(action: Действие) -> None:
        if action not in problem.actions:
            raise HTTPException(409, "Това не решава този проблем.")

    @app.get("/health")
    def health() -> dict:
        return {"state": "recovery", "instance": INSTANCE, "can_restart": supervised(), "problem": problem.model_dump()}

    app.include_router(router)

    @app.post("/recovery/restore", response_model=DoneOut)
    def restore_copy(body: CopyIn) -> DoneOut:
        allowed("копие")
        try:
            _, missing = backup.restore(copy_or_404(body.place, body.name))
        except (backup.BackupError, OSError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return DoneOut(restarting=restart_soon(), missing_recordings=missing)

    @app.post("/recovery/reset", response_model=DoneOut)
    def reset(body: ResetIn) -> DoneOut:
        allowed("нулиране")
        try:
            backup.reset()
        except (backup.BackupError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return DoneOut(restarting=restart_soon())

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
    def unavailable(path: str) -> JSONResponse:
        return JSONResponse({"detail": problem.text, "recovery": problem.model_dump()}, 503)

    return app
