"""Резервното копие: прави се, пази се, връща се — и никога не съдържа ключа."""

import json
import sqlite3
import time
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sekretar import backup, db, settings
from sekretar.api import create_app
from sekretar.worker import single_instance

BODY = {"base_url": "http://127.0.0.1:8888/v1", "draft_model": "qwen", "proofread_model": "gemma",
        "proofread": False, "asr_device": "cpu"}


@pytest.fixture
def place(tmp_path, monkeypatch):
    """Приложение с едно заседание и папка за втория диск."""
    data = tmp_path / "data"
    monkeypatch.setenv("SEKRETAR_DATABASE_URL", f"sqlite:///{(data / 'sekretar.db').as_posix()}")
    monkeypatch.setenv("SEKRETAR_BACKUP_DIR", str(data / "backup"))
    monkeypatch.setenv("SEKRETAR_VOICEPRINTS_DIR", str(data / "voiceprints"))
    monkeypatch.setenv("SEKRETAR_RECORDINGS_DIR", str(data / "recordings"))
    monkeypatch.setenv("SEKRETAR_SETTINGS_FILE", str(data / "settings.json"))
    monkeypatch.setenv("SEKRETAR_WORKER_LOCK", str(data / "worker.lock"))
    (data / "voiceprints").mkdir(parents=True)
    (data / "voiceprints" / "sak.json").write_text('{"а": 1}', encoding="utf-8")
    (data / "recordings" / "1").mkdir(parents=True)
    (data / "recordings" / "1" / "запис.mp4").write_bytes(b"video")
    engine = db.make_engine()
    with db.make_session_factory(engine)() as session:
        org = db.Organization(slug="sak", name="Съвет")
        session.add(db.Meeting(organization=org, date="2026-03-31", agenda=[], absent=[], status="качено",
                               recording_path=str(data / "recordings" / "1" / "запис.mp4")))
        session.commit()
    engine.dispose()
    (tmp_path / "disk").mkdir()
    return data, tmp_path / "disk"


def _rename(data: Path, name: str) -> None:
    with closing(sqlite3.connect(data / "sekretar.db")) as c:
        c.execute("UPDATE organizations SET name = ?", (name,))
        c.commit()


def _name(data: Path) -> str:
    with closing(sqlite3.connect(data / "sekretar.db")) as c:
        return c.execute("SELECT name FROM organizations").fetchone()[0]


def test_копие_без_ключа_и_без_повторения(place) -> None:
    data, _ = place
    settings.save(**BODY, api_key="sk-secret")
    assert backup.run() == [] and backup.run() == []
    (made,) = backup.copies(data / "backup")  # втория път няма промени
    with zipfile.ZipFile(made) as z:
        assert set(z.namelist()) == {"sekretar.db", "settings.json", "voiceprints/sak.json"}
        assert all(b"sk-secret" not in z.read(n) for n in z.namelist())
    _rename(data, "Нов")
    assert backup.run() == []
    assert len(backup.copies(data / "backup")) == 2


def test_пазят_се_последните_и_по_едно_на_месец(tmp_path) -> None:
    for month, day in [(1, 5), (1, 20), (2, 3), *((3, d) for d in range(1, 15))]:
        (tmp_path / f"sekretar-2026-{month:02}-{day:02}-120000.zip").write_bytes(b"")
    (tmp_path / "sekretar-мое.zip").write_bytes(b"")
    backup._prune(tmp_path)
    assert [p.name[9:19] for p in backup.copies(tmp_path)] == [
        "2026-01-20", "2026-02-03", *(f"2026-03-{d:02}" for d in range(5, 15))]
    assert (tmp_path / "sekretar-мое.zip").exists()


def test_повредена_база_не_измества_старите_копия(place) -> None:
    data, _ = place
    backup.run()
    before = backup.copies(data / "backup")
    (data / "sekretar.db").write_bytes(b"x" * 5000)
    assert backup.run() and backup.copies(data / "backup") == before
    assert "Старите копия са запазени" in backup.status()["local_error"]


def test_втората_папка(place) -> None:
    data, disk = place
    settings.save(**BODY, backup_dir=str(disk))
    settings.save(**BODY)  # запис без папката не я маха
    assert backup.run() == []
    there = disk / "sekretar-backup"
    assert len(backup.copies(there)) == 1 and (there / "recordings/1/запис.mp4").read_bytes() == b"video"
    first = backup.status()["second_at"]
    assert first

    # Друг запис със същия номер не изтрива стария.
    (data / "recordings/1/запис.mp4").write_bytes(b"another video")
    assert backup.run() == []
    assert sorted(p.read_bytes() for p in (there / "recordings/1").iterdir()) == [b"another video", b"video"]

    # Изключен или друг диск: нищо не се създава, предишното време остава.
    there.rename(disk / "друго")
    assert "не е включен" in backup.run()[0]
    state = backup.status()
    assert not there.exists() and state["second_new"] and state["second_at"] >= first
    assert backup.run(new_disk=True) == [] and backup.copies(there)
    assert settings.save(**BODY, backup_dir="").backup_dir is None


def test_няма_място(place, monkeypatch) -> None:
    _, disk = place
    settings.save(**BODY, backup_dir=str(disk))
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda _: type("U", (), {"free": 1})())
    assert "Няма място" in backup.run()[0]
    assert not list(disk.rglob("*.mp4")) and backup.copies(disk / "sekretar-backup")


def test_невалидна_втора_папка(place) -> None:
    data, disk = place
    for wrong in ("архив", str(disk / "няма"), str(data / "recordings")):
        with pytest.raises(ValueError):
            settings.save(**BODY, backup_dir=wrong)


def test_възстановяване(place) -> None:
    data, disk = place
    settings.save(**BODY, api_key="sk-secret", backup_dir=str(disk))
    backup.run()
    (archive,) = backup.copies(disk / "sekretar-backup")
    _rename(data, "Сбъркано")
    (data / "voiceprints/sak.json").write_text("{}", encoding="utf-8")
    (data / "recordings/1/запис.mp4").unlink()
    saved, missing = backup.restore(archive)
    assert (_name(data), missing) == ("Съвет", [])
    assert json.loads((data / "voiceprints/sak.json").read_text(encoding="utf-8")) == {"а": 1}
    assert (data / "recordings/1/запис.mp4").read_bytes() == b"video"
    assert settings.load().api_key == "sk-secret"  # същият адрес на този компютър
    with closing(sqlite3.connect(saved / "sekretar.db")) as c:
        assert c.execute("SELECT name FROM organizations").fetchone()[0] == "Сбъркано"
    assert not any("sk-secret" in p.read_text(encoding="utf-8", errors="ignore") for p in saved.rglob("*.json"))


def test_не_възстановява_повредено_или_при_пуснато_приложение(place) -> None:
    data, _ = place
    backup.run()
    (archive,) = backup.copies(data / "backup")
    _rename(data, "Сега")
    lock = single_instance(data / "worker.lock")
    with pytest.raises(backup.BackupError, match="върви"):
        backup.restore(archive)
    lock.close()
    whole = archive.read_bytes()
    for at in range(40, len(whole), len(whole) // 25):  # повредата дава различни грешки според мястото
        raw = bytearray(whole)
        raw[at:at + 40] = bytes(b ^ 0xFF for b in raw[at:at + 40])
        archive.write_bytes(raw)
        with pytest.raises(backup.BackupError, match="повредено"):
            backup.restore(archive)
    assert _name(data) == "Сега"


def test_бутонът(place) -> None:
    client = TestClient(create_app())
    assert client.get("/backup").json()["local_at"] is None
    assert client.post("/backup").status_code == 202
    deadline = time.monotonic() + 10
    while (state := client.get("/backup").json())["running"] or not state["local_at"]:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert state["count"] == 1 and state["local_error"] is None


def test_възстановяване_при_работещо_приложение(place) -> None:
    data, disk = place
    settings.save(**BODY, api_key="sk-secret", backup_dir=str(disk))
    app = create_app()
    client = TestClient(app)
    with app.state.session_factory() as session:  # копието е направено, докато задача чака
        session.add(db.Job(meeting_id=1, kind="чернова", status="чака"))
        session.commit()
    backup.run()
    copy = next(c for c in client.get("/backup/copies").json() if c["place"] == "second")
    assert "задача" in client.post("/backup/restore", json=copy).json()["detail"]

    with app.state.session_factory() as session:
        session.query(db.Job).delete()
        org = session.query(db.Organization).one()
        org.name = "Сбъркано"
        session.add(db.Meeting(organization=org, date="2026-04-30", recording_path=""))
        session.commit()
    (data / "recordings/1/запис.mp4").unlink()
    rows = client.get(f"/backup/copies/second/{copy['name']}").json()
    assert [(r["date"], r["copy"] is None, r["now"] is None) for r in rows] == [
        ("2026-04-30", True, False), ("2026-03-31", False, False)]

    assert client.post("/backup/restore", json=copy).status_code == 200
    assert client.get("/organizations").json()[0]["name"] == "Съвет"  # същата отворена база
    (meeting,) = client.get("/meetings").json()
    assert [j["status"] for j in meeting["jobs"]] == ["грешка"]  # чакащата от копието не тръгва сама
    assert settings.load().api_key == "sk-secret"
    deadline = time.monotonic() + 10
    while backup.running() or not (data / "recordings/1/запис.mp4").exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)

    # И връщането е обратимо.
    newest = client.get("/backup/copies").json()[0]
    assert newest["place"] == "local"
    assert client.post("/backup/restore", json=newest).status_code == 200
    assert client.get("/organizations").json()[0]["name"] == "Сбъркано"


def test_копие_отпреди_нова_колона(place) -> None:
    data, _ = place
    with closing(sqlite3.connect(data / "sekretar.db")) as c:
        c.execute("ALTER TABLE meetings DROP COLUMN details")
        c.commit()
    backup.run()
    client = TestClient(create_app())
    (copy,) = client.get("/backup/copies").json()
    assert client.post("/backup/restore", json=copy).status_code == 200
    assert client.get("/meetings/1").json()["details"]["номер"] == ""


def test_само_копие_от_списъка(place) -> None:
    client = TestClient(create_app())
    for name in ("..%5Csekretar.db", "sekretar.db", "sekretar-2026-01-01-000000.zip"):
        assert client.get(f"/backup/copies/local/{name}").status_code == 404
        assert client.post("/backup/restore", json={"place": "local", "name": name}).status_code == 404


def test_новото_заседание_не_презаписва_чужд_запис(place) -> None:
    data, _ = place
    (data / "recordings/2").mkdir()
    (data / "recordings/2/запис.mp4").write_bytes(b"old")
    client = TestClient(create_app())
    made = client.post("/meetings", data={"organization": "sak", "date": "2026-05-01"},
                       files={"recording": ("з.mp4", b"new", "video/mp4")}).json()
    assert client.get(f"/meetings/{made['id']}/recording").content == b"new"
    assert (data / "recordings/2/запис.mp4").read_bytes() == b"old"
