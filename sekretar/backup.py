"""Резервно копие на базата, гласовите проби, настройките и записите.

Прави се при пускане и от страницата „Настройки“, където се и възстановява.
``python -m sekretar.backup --restore ФАЙЛ`` е за случай, в който приложението не тръгва.

Копието е един zip в ``data/backup``: снимка на базата, отпечатъците и настройките
без ключа. Пазят се последните ``KEEP`` и по едно на месец. Ако в настройките е
избрана втора папка (външен диск), там отиват същите копия, а от записите — само
новите. Втората папка се познава по подпапката ``sekretar-backup``: без нея дискът
не е включен и не се пише нищо (под Linux празната точка за монтиране е на
вътрешния диск).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
import zlib
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from sekretar import db, settings
from sekretar.worker import single_instance

KEEP = 10
FOLDER = "sekretar-backup"
_NAME_RE = re.compile(r"^sekretar-(\d{4}-\d{2}-\d{2}-\d{6})\.zip$")
_STAMP = "%Y-%m-%d-%H%M%S"
_DB = "sekretar.db"
_SETTINGS = "settings.json"
_VOICES = "voiceprints/"
# Според мястото на повредата zipfile дава различни грешки.
_DAMAGED = (zipfile.BadZipFile, zlib.error, OSError, EOFError, ValueError, RuntimeError)


class BackupError(Exception):
    """Съобщение за потребителя."""


def _local() -> Path:
    return Path(os.environ.get("SEKRETAR_BACKUP_DIR", "data/backup"))


def _voices() -> Path:
    return Path(os.environ.get("SEKRETAR_VOICEPRINTS_DIR", "data/voiceprints"))


def _recordings() -> Path:
    return Path(os.environ.get("SEKRETAR_RECORDINGS_DIR", "data/recordings"))


def _database() -> Path:
    url = os.environ.get("SEKRETAR_DATABASE_URL", db.DEFAULT_URL)
    if not url.startswith("sqlite:///"):
        raise BackupError("Базата не е SQLite — копието ѝ се прави с pg_dump.")
    return Path(url.removeprefix("sqlite:///"))


def _connect(path: Path, mode: str = "rw") -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=30)


def taken_at(path: Path) -> datetime:
    return datetime.strptime(_NAME_RE.match(path.name)[1], _STAMP)  # type: ignore[index]


def copies(folder: Path) -> list[Path]:
    """Копията в папката, от най-старото."""
    return sorted(p for p in folder.glob("sekretar-*.zip") if _NAME_RE.match(p.name)) if folder.is_dir() else []


def _kept(paths: list[Path]) -> set[str]:
    """Последните ``KEEP`` и последното за всеки месец."""
    names = sorted(p.name for p in paths)
    monthly = {name[:len("sekretar-2026-12")]: name for name in names}
    return {*names[-KEEP:], *monthly.values()}


def _prune(folder: Path) -> None:
    paths = copies(folder)
    keep = _kept(paths)
    for path in paths:
        if path.name not in keep:
            path.unlink()


def _check_db(path: Path) -> None:
    try:
        with closing(_connect(path)) as connection:
            ok = connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        ok = False
    if not ok:
        raise BackupError("Базата е повредена. Старите копия са запазени.")


def _verify(path: Path) -> None:
    """Чете целия файл и сверява контролните суми."""
    try:
        with zipfile.ZipFile(path) as z:
            bad = z.testzip()
            if bad is None and _DB in z.namelist():
                return
    except _DAMAGED:
        pass
    raise BackupError(f"Копието {path.name} е повредено.")


def _contents(path: Path) -> dict[str, tuple[int, int]]:
    try:
        with zipfile.ZipFile(path) as z:
            return {i.filename: (i.CRC, i.file_size) for i in z.infolist()}
    except _DAMAGED:
        return {}


def _copy(source: Path, target: Path) -> None:
    """Копира през временен файл: прекъснато копиране не оставя половин файл с истинското име."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    try:
        shutil.copy2(source, part)
        with open(part, "rb+") as f:
            os.fsync(f.fileno())
        if part.stat().st_size != source.stat().st_size:
            raise BackupError(f"{source.name} не се копира докрай.")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


# --- Състояние за страницата „Настройки“ ------------------------------------


def _state() -> dict:
    try:
        return json.loads((_local() / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _note(**fields: object) -> None:
    folder = _local()
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / "status.json.tmp"
    temporary.write_text(json.dumps({**_state(), **fields}, ensure_ascii=False), encoding="utf-8")
    try:
        os.replace(temporary, folder / "status.json")
    except PermissionError:  # точно сега го чете страницата; следващата бележка ще мине
        temporary.unlink(missing_ok=True)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def running() -> bool:
    lock = single_instance(_local() / "backup.lock")
    if lock is None:
        return True
    lock.close()
    return False


def status() -> dict:
    state = _state()
    second = settings.load().backup_dir
    same = second is not None and state.get("second_dir") == second
    paths = copies(_local())
    return {
        "running": running(),
        "local_dir": str(_local().resolve()),
        "local_at": taken_at(paths[-1]).astimezone().isoformat() if paths else None,
        "local_checked_at": state.get("local_checked_at"),
        "local_error": state.get("local_error"),
        "count": len(paths),
        "second_dir": second,
        "second_at": state.get("second_at") if same else None,
        "second_error": state.get("second_error") if same else None,
        "progress": state.get("progress"),
        # Папката я има, но на този диск още не е правено копие.
        "second_new": second is not None and Path(second).is_dir() and not (Path(second) / FOLDER).is_dir(),
    }


# --- Копиране ---------------------------------------------------------------


def make_local() -> Path | None:
    """Ново копие в ``data/backup``; без промени след последното не се прави ново."""
    database = _database()
    if not database.exists():
        return None
    folder = _local()
    folder.mkdir(parents=True, exist_ok=True)
    previous = copies(folder)
    with tempfile.TemporaryDirectory(dir=folder, prefix="tmp-") as tmp:
        snapshot = Path(tmp) / _DB
        try:
            with closing(_connect(database)) as source, closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
        except sqlite3.DatabaseError as exc:
            raise BackupError(f"Базата не може да се прочете: {exc}. Старите копия са запазени.") from exc
        _check_db(snapshot)
        stored = settings._read().model_dump(exclude_none=True, exclude=settings.KEYS)
        made = Path(tmp) / "copy.zip"
        with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snapshot, _DB)
            z.writestr(_SETTINGS, json.dumps(stored, ensure_ascii=False, indent=2))
            for path in sorted(_voices().glob("*.json")):
                z.write(path, _VOICES + path.name)
        _verify(made)
        if previous and _contents(previous[-1]) == _contents(made):
            return previous[-1]
        stamp = datetime.now()
        while (path := folder / f"sekretar-{stamp.strftime(_STAMP)}.zip").exists():
            time.sleep(0.2)
            stamp = datetime.now()
        os.replace(made, path)
    _prune(folder)
    return path


def _recorded_files() -> list[tuple[Path, Path]]:
    """(файл, място в копието) на записите от базата — недокачен запис още не е в нея."""
    with closing(_connect(_database())) as connection:
        rows = connection.execute("SELECT recording_path FROM meetings").fetchall()
    result = []
    for (text,) in rows:
        path = Path(text or "")
        if not text or not path.is_file():
            continue
        try:
            place = path.resolve().relative_to(_recordings().resolve())
        except ValueError:
            place = Path(path.parent.name) / path.name
        result.append((path, place))
    return result


def second_folder(new_disk: bool = False) -> Path | None:
    """Папката на втория диск; None — не е избрана. ``new_disk`` я създава на нов диск."""
    chosen = settings.load().backup_dir
    if chosen is None:
        return None
    folder = Path(chosen) / FOLDER
    if new_disk and Path(chosen).is_dir():
        folder.mkdir(exist_ok=True)
    if not folder.is_dir():
        raise BackupError(f"Няма {folder} — дискът не е включен или е друг.")
    return folder


def make_second(folder: Path) -> None:
    """Същите копия и новите записи във втората папка."""
    here, there = copies(_local()), copies(folder)
    have = {p.name for p in there}
    keep = _kept([*here, *there])
    for path in here:
        if path.name in keep and path.name not in have:
            _copy(path, folder / path.name)
            _verify(folder / path.name)
    _prune(folder)

    new = []
    for source, place in _recorded_files():
        target = folder / "recordings" / place
        if not target.exists() or target.stat().st_size != source.stat().st_size:
            new.append((source, target))
    needed = sum(source.stat().st_size for source, _ in new)
    if needed > (free := shutil.disk_usage(folder).free):
        raise BackupError(f"Няма място за записите: трябват {needed / 1e9:.1f} GB, свободни са {free / 1e9:.1f} GB.")
    for i, (source, target) in enumerate(new, start=1):
        _note(progress=f"запис {i} от {len(new)}")
        if target.exists():  # друг запис със същия номер — старият не се губи
            target.rename(target.with_name(f"{target.stem} (до {datetime.now().strftime(_STAMP)}){target.suffix}"))
        _copy(source, target)


def run(local: bool = True, second: bool = True, new_disk: bool = False) -> list[str]:
    """Прави копията; връща грешките. Едновременно върви само едно копиране."""
    for _ in range(5):
        if (lock := single_instance(_local() / "backup.lock")) is not None:
            break
        time.sleep(0.3)
    else:
        return ["Вече се прави копие."]
    errors: list[str] = []
    try:
        if local:
            try:
                make_local()
                _note(local_checked_at=_now(), local_error=None)
            except (BackupError, OSError, ValueError) as exc:
                errors.append(str(exc))
                _note(local_error=str(exc))
        if second:
            chosen = None
            try:
                chosen = settings.load().backup_dir
                if (folder := second_folder(new_disk)) is not None:
                    _note(progress="копие на базата")
                    make_second(folder)
                    _note(second_dir=chosen, second_at=_now(), second_error=None)
            except (BackupError, OSError, ValueError, sqlite3.DatabaseError) as exc:
                errors.append(str(exc))
                known = _state().get("second_dir") == chosen
                _note(second_dir=chosen, second_error=str(exc), **({} if known else {"second_at": None}))
        return errors
    finally:
        _note(progress=None)
        lock.close()


# --- Възстановяване ---------------------------------------------------------


def _opened(archive: Path, folder: Path) -> tuple[Path, settings.Stored | None, dict[str, bytes]]:
    """(база, настройки, отпечатъци) от копието; базата е проверена и е в ``folder``."""
    _verify(archive)
    with zipfile.ZipFile(archive) as z:
        (fresh := folder / _DB).write_bytes(z.read(_DB))
        stored = settings.Stored.model_validate_json(z.read(_SETTINGS)) if _SETTINGS in z.namelist() else None
        prints = {Path(n).name: z.read(n) for n in z.namelist() if n.startswith(_VOICES) and n.endswith(".json")}
    _check_db(fresh)
    return fresh, stored, prints


def _put_files(stored: settings.Stored | None, prints: dict[str, bytes]) -> None:
    """Отпечатъците и настройките от копието. Ключът и втората папка остават тези на компютъра."""
    voices = _voices()
    voices.mkdir(parents=True, exist_ok=True)
    for path in voices.glob("*.json"):
        if path.name not in prints:
            path.unlink()
    for name, data in prints.items():
        (voices / name).write_bytes(data)
    if stored is None:
        return
    try:
        now = settings._read()
    except ValueError:
        now = settings.Stored()
    if now.api_key and now.base_url == stored.base_url:
        stored.api_key = now.api_key
    for service, mine in now.external.items():
        if mine.key and (theirs := stored.external.setdefault(service, mine.model_copy())).url == mine.url:
            theirs.key = mine.key
    stored.backup_dir = now.backup_dir or stored.backup_dir
    settings._write(stored)


def _put_recordings(archive: Path) -> None:
    """Липсващите записи, ако до копието има такива (втората папка)."""
    copied = archive.parent / "recordings"
    for source in sorted(copied.rglob("*")) if copied.is_dir() else ():
        target = _recordings() / source.relative_to(copied)
        if source.is_file() and source.suffix != ".part" and not target.exists():
            _note(progress=f"връща записа {source.relative_to(copied)}")
            _copy(source, target)


def missing_recordings() -> list[str]:
    with closing(_connect(_database())) as connection:
        paths = [row[0] for row in connection.execute("SELECT recording_path FROM meetings")]
    return [p for p in paths if p and not Path(p).exists()]


def _places() -> dict[str, Path]:
    try:
        second = settings.load().backup_dir
    except ValueError:  # повредените настройки не пречат на местните копия
        second = None
    return {"local": _local(), **({"second": Path(second) / FOLDER} if second else {})}


def listing() -> list[dict]:
    """Копията за избор, от най-новото; еднаквите на двете места са отделни редове."""
    rows = [{"place": place, "name": p.name, "at": taken_at(p).astimezone().isoformat(), "size": p.stat().st_size}
            for place, folder in _places().items() for p in copies(folder)]
    return sorted(rows, key=lambda r: (r["name"], r["place"]), reverse=True)


def find(place: str, name: str) -> Path:
    folder = _places().get(place)
    path = folder / name if folder and _NAME_RE.fullmatch(name) else None
    if path is None or not path.is_file():
        raise BackupError("Няма такова копие. Включен ли е дискът?")
    return path


def _meetings(database: Path) -> dict[tuple, dict]:
    """Заседанията в база от коя да е версия на приложението."""
    with closing(_connect(database)) as c:
        rows = c.execute(
            "SELECT m.id, m.created_at, m.date, o.name FROM meetings m JOIN organizations o ON o.id = m.organization_id")
        result = {(i, made): {"date": day, "organization": org, "version": None, "saved_at": None, "approved": False}
                  for i, made, day, org in rows}
        last = {i: (n, saved) for i, n, saved in c.execute(
            "SELECT meeting_id, version, created_at FROM protocol_versions ORDER BY version")}
        approved = {i for (i,) in c.execute("SELECT meeting_id FROM protocol_versions WHERE approved")}
    for (i, _), meeting in result.items():
        meeting["approved"] = i in approved
        if i in last:
            meeting["version"], saved = last[i]
            meeting["saved_at"] = datetime.fromisoformat(saved).replace(tzinfo=UTC).isoformat()
    return result


def compare(archive: Path) -> list[dict]:
    """Заседанията в копието и сега — какво ще се върне и какво ще се загуби."""
    with tempfile.TemporaryDirectory(dir=_local(), prefix="tmp-") as tmp:
        then = _meetings(_opened(archive, Path(tmp))[0])
    try:
        now = _meetings(_database())
    except sqlite3.DatabaseError:  # сегашната липсва или не се чете
        now = {}
    keys = sorted({*then, *now}, key=lambda k: (now.get(k) or then[k])["date"], reverse=True)
    return [{"date": (m := now.get(k) or then[k])["date"], "organization": m["organization"],
             "copy": then.get(k), "now": now.get(k)} for k in keys]


def _busy() -> bool:
    with closing(_connect(_database())) as c:
        return c.execute("SELECT count(*) FROM jobs WHERE status IN ('чака', 'работи')").fetchone()[0] > 0


def restore_live(archive: Path) -> None:
    """Връща копие при работещо приложение; сегашното състояние първо става ново копие.

    Базата се презаписва в една транзакция (sqlite3 backup), затова API-то и работникът
    не се спират. Записите от втората папка се копират след това, отделно.
    """
    lock = single_instance(_local() / "backup.lock")
    if lock is None:
        raise BackupError("В момента се прави копие. Изчакайте да завърши.")
    try:
        if _busy():
            raise BackupError("Има задача, която работи или чака. Изчакайте да завърши.")
        with tempfile.TemporaryDirectory(dir=_local(), prefix="tmp-") as tmp:
            # Първо се отваря избраното: новото копие може да измести най-старото.
            fresh, stored, prints = _opened(archive, Path(tmp))
            # Колоните, добавени след копието, и задачите, прекъснати с него.
            engine = db.make_engine(f"sqlite:///{fresh.as_posix()}")
            engine.dispose()
            with closing(sqlite3.connect(fresh)) as c:
                c.execute("UPDATE meetings SET status = 'грешка' WHERE id IN "
                          "(SELECT meeting_id FROM jobs WHERE status IN ('чака', 'работи'))")
                c.execute("UPDATE jobs SET status = 'грешка', error = 'прекъсната — базата е върната от копие' "
                          "WHERE status IN ('чака', 'работи')")
                c.commit()
            make_local()
            if _busy():
                raise BackupError("Междувременно е пусната задача. Изчакайте да завърши.")
            with closing(sqlite3.connect(fresh)) as source, closing(_connect(_database())) as target:
                source.backup(target)
            _put_files(stored, prints)
        _note(local_checked_at=_now(), local_error=None)
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"Базата не може да се запише: {exc}. Опитайте пак.") from exc
    finally:
        lock.close()


def finish_restore(archive: Path) -> None:
    """Липсващите записи от втората папка — може да отнеме минути."""
    lock = single_instance(_local() / "backup.lock")
    if lock is None:
        return
    try:
        _put_recordings(archive)
    except (BackupError, OSError) as exc:
        _note(second_error=f"Записите не се върнаха докрай: {exc}")
    finally:
        _note(progress=None)
        lock.close()


def _set_aside(database: Path, reason: str) -> tuple[Path, list[Path]]:
    """Запазва файловете на базата, както са. Дава папката и журналите ѝ."""
    saved = _local() / f"преди-{reason}-{datetime.now().strftime(_STAMP)}"
    saved.mkdir(parents=True)
    journals = [database.with_name(database.name + s) for s in ("-journal", "-wal", "-shm")]
    for path in (database, *journals):
        if not path.exists():
            continue
        try:
            shutil.copy2(path, saved / path.name)
        except OSError:  # не се чете; преместването не чете съдържанието
            os.replace(path, saved / path.name)
    return saved, journals


def reset() -> Path:
    """Нова празна база. Старата се запазва; записите и гласовите проби остават на мястото си."""
    database = _database()
    worker = single_instance(Path(os.environ.get("SEKRETAR_WORKER_LOCK", "data/worker.lock")))
    if worker is None:
        raise BackupError("Работникът още върви. Рестартирайте приложението и опитайте пак.")
    try:
        database.parent.mkdir(parents=True, exist_ok=True)
        saved, journals = _set_aside(database, "нулиране")
        with tempfile.TemporaryDirectory(dir=database.parent, prefix="reset-") as tmp:
            db.make_engine(f"sqlite:///{(fresh := Path(tmp) / _DB).as_posix()}").dispose()
            for path in journals:
                path.unlink(missing_ok=True)
            os.replace(fresh, database)
        return saved
    finally:
        worker.close()


def restore(archive: Path) -> tuple[Path, list[str]]:
    """Връща копие при спряно приложение, дори сегашната база да е повредена.

    Дава папката със сегашните файлове и липсващите записи.
    """
    database, voices = _database(), _voices()
    worker = single_instance(Path(os.environ.get("SEKRETAR_WORKER_LOCK", "data/worker.lock")))
    if worker is None:
        raise BackupError("Работникът още върви. Спрете приложението с Ctrl+C и опитайте пак.")
    try:
        database.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=database.parent, prefix="restore-") as tmp:
            fresh, stored, prints = _opened(archive, Path(tmp))
            # Първо се запазва сегашното, както е.
            saved, journals = _set_aside(database, "възстановяване")
            if voices.is_dir():
                shutil.copytree(voices, saved / "voiceprints")
            try:
                current = settings._read().model_dump_json(exclude_none=True, exclude=settings.KEYS)
                (saved / _SETTINGS).write_text(current, encoding="utf-8")
            except ValueError:
                pass  # повреден файл с настройки; в него може да е ключът
            # Стар журнал би се приложил върху върнатата база и би я повредил.
            for path in journals:
                path.unlink(missing_ok=True)
            os.replace(fresh, database)
        _put_files(stored, prints)
        _put_recordings(archive)
        _note(progress=None)
        return saved, missing_recordings()
    finally:
        worker.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sekretar.backup", description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--only", choices=["local", "second"], help="само в data/backup или само във втората папка")
    parser.add_argument("--list", action="store_true", help="покажи копията")
    parser.add_argument("--restore", metavar="ФАЙЛ", type=Path, help="върни състоянието от това копие")
    parser.add_argument("--yes", action="store_true", help="без въпрос при възстановяване")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        if args.list:
            second = settings.load().backup_dir
            for folder in (_local(), *([Path(second) / FOLDER] if second else [])):
                print(folder)
                for path in copies(folder):
                    print(f"  {path.name}  {taken_at(path):%d.%m.%Y %H:%M}  {path.stat().st_size / 1e6:.1f} MB")
            return 0
        if args.restore:
            from sekretar.run import API_PORT, port_taken

            if port_taken(API_PORT):
                raise BackupError("Приложението върви. Спрете го с Ctrl+C и опитайте пак.")
            _verify(args.restore)
            print(f"Базата, гласовите проби и настройките ще станат каквито са в {args.restore.name}.")
            if not args.yes and input("Сегашните се запазват отделно. Напишете „да“: ").strip().lower() != "да":
                print("Отказано — нищо не е променено.")
                return 1
            saved, missing = restore(args.restore)
            print(f"Готово. Предишното състояние е в {saved}.")
            for path in missing:
                print(f"Липсва записът {path} — копирайте го от другия диск.")
            return 0
    except (BackupError, OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    errors = run(local=args.only != "second", second=args.only != "local")
    for error in errors:
        print(f"Резервно копие: {error}", file=sys.stderr)
    if not errors and args.only != "second" and (paths := copies(_local())):
        print(f"Резервно копие: {paths[-1].name}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
