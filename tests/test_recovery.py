"""Режимът за възстановяване предлага само това, което решава проблема."""

import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from test_backup import _name, _rename, place  # noqa: F401 — place е fixture

from sekretar import backup, db, recovery, worker
from sekretar.api import create_app


def _damage(path) -> None:
    raw = bytearray(path.read_bytes())
    raw[4096:] = b"\x99" * (len(raw) - 4096)
    path.write_bytes(raw)


def test_здрава_база_и_първо_пускане(place) -> None:
    data, _ = place
    assert recovery.diagnose() is None
    (data / "sekretar.db").unlink()
    backup.shutil.rmtree(data / "recordings")
    assert recovery.diagnose() is None


@pytest.mark.parametrize(("message", "kind", "actions"), [
    ("database disk image is malformed", "повредена", ["копие", "нулиране", "рестарт"]),
    ("database is locked", "заета", ["рестарт"]),
    ("database or disk is full", "диск", ["рестарт"]),
    ("attempt to write a readonly database", "диск", ["рестарт"]),
    ("disk I/O error", "диск", ["рестарт", "копие"]),
    ("no such column: x", "друга", ["рестарт", "копие", "нулиране"]),
])
def test_действията_са_според_проблема(message, kind, actions) -> None:
    problem = recovery.classify(OperationalError("SELECT", {}, sqlite3.OperationalError(message)))
    assert (problem.kind, problem.actions) == (kind, actions)


def test_заета_база(place) -> None:
    data, _ = place
    with closing(sqlite3.connect(data / "sekretar.db")) as c:
        c.execute("BEGIN EXCLUSIVE")
        c.execute("PRAGMA busy_timeout = 0")
        problem = recovery.diagnose()
    assert problem.kind == "заета"
    client = TestClient(recovery.recovery_app(problem))
    assert client.post("/recovery/reset", json={"confirm": "нулирай"}).status_code == 409
    assert _name(data) == "Съвет"


def test_повредена_база_се_връща_от_копие(place, monkeypatch, capsys) -> None:
    data, _ = place
    backup.run()
    _damage(data / "sekretar.db")
    damaged = (data / "sekretar.db").read_bytes()
    problem = recovery.diagnose()
    assert problem.kind == "повредена"
    monkeypatch.setattr(worker.sys.stdout, "reconfigure", lambda **k: None, raising=False)
    assert worker.main(["--once"]) == 1

    client = TestClient(recovery.recovery_app(problem))
    assert client.get("/health").json()["state"] == "recovery"
    answer = client.get("/meetings")
    assert answer.status_code == 503 and answer.json()["recovery"]["kind"] == "повредена"
    (copy,) = client.get("/backup/copies").json()
    (row,) = client.get(f"/backup/copies/local/{copy['name']}").json()
    assert row["copy"] and row["now"] is None
    assert client.post("/recovery/restore", json=copy).json() == {"restarting": False, "missing_recordings": []}
    assert recovery.diagnose() is None and _name(data) == "Съвет"
    (saved,) = (data / "backup").glob("преди-възстановяване-*/sekretar.db")
    assert saved.read_bytes() == damaged


def test_липсваща_база_не_става_тихо_празна(place) -> None:
    data, _ = place
    (data / "sekretar.db").unlink()
    problem = recovery.diagnose()
    assert problem.kind == "липсва" and not (data / "sekretar.db").exists()


def test_нулиране(place) -> None:
    data, _ = place
    _damage(data / "sekretar.db")
    client = TestClient(recovery.recovery_app(recovery.diagnose()))
    assert client.post("/recovery/reset", json={"confirm": "да"}).status_code == 422
    assert client.post("/recovery/reset", json={"confirm": "нулирай"}).status_code == 200
    assert recovery.diagnose() is None
    assert TestClient(create_app()).get("/meetings").json() == []
    assert list((data / "backup").glob("преди-нулиране-*/sekretar.db")) and (data / "recordings/1/запис.mp4").exists()


def test_проблем_по_време_на_работа(place) -> None:
    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)
    with app.state.session_factory() as session:
        session.connection().exec_driver_sql("ALTER TABLE meetings RENAME TO other")
        session.commit()
    answer = client.get("/meetings")
    assert answer.status_code == 503 and answer.json()["recovery"]["actions"] == ["рестарт"]
    # В работещото приложение няма нулиране.
    assert client.post("/recovery/reset", json={"confirm": "нулирай"}).status_code in (404, 405)


def test_рестарт(place, monkeypatch) -> None:
    app = create_app()
    client = TestClient(app)
    assert client.post("/restart", json={}).status_code == 409  # пуснато е ръчно
    monkeypatch.setenv("SEKRETAR_SUPERVISED", "1")
    calls = []
    monkeypatch.setattr(recovery.threading, "Timer", lambda *a: type("T", (), {"start": lambda s: calls.append(a[2])})())
    with app.state.session_factory() as session:
        session.add(db.Job(meeting_id=1, kind="чернова", status="работи"))
        session.commit()
    assert client.post("/restart", json={}).status_code == 423 and not calls
    assert client.post("/restart", json={"force": True}).status_code == 202 and calls == [[recovery.RESTART_CODE]]
