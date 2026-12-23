"""Тестове за пускането на цялото приложение."""

import os
import socket
import subprocess
import sys
from pathlib import Path

from sekretar import run
from sekretar.run import old_instances, port_taken, read_env, stop
from sekretar.worker import single_instance


def test_чете_env(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text('# коментар\n\nA=1\nexport B = "две думи"\nC=x=y\nбез равно\n', encoding="utf-8-sig")
    assert read_env(path) == {"A": "1", "B": "две думи", "C": "x=y"}
    assert read_env(tmp_path / "няма") == {}


def test_зает_порт() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert port_taken(port)
    assert not port_taken(port)


def test_спира_и_децата() -> None:
    # Детето държи изхода отворен: read() свършва едва когато и то е спряно.
    child = "import time; print('готово', flush=True); time.sleep(60)"
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-X', 'utf8', '-c', {child!r}])"
    process = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-c", parent], stdout=subprocess.PIPE, encoding="utf-8",
        start_new_session=os.name != "nt",
    )
    assert process.stdout.readline().strip() == "готово"
    stop(process)
    assert process.stdout.read() == ""


def test_намира_старото_копие_но_не_себе_си() -> None:
    processes = {
        1: (0, "explorer.exe"),
        10: (1, "cmd.exe /c start.cmd"), 11: (10, r".venv\Scripts\python -X utf8 -m sekretar.run"),
        12: (11, "python.exe -X utf8 -m sekretar.run"), 13: (12, "python -m uvicorn sekretar.api:app --port 8000"),
        20: (1, "cmd.exe /c start.cmd"), 21: (20, "python -m sekretar.run"), 22: (21, "python -m sekretar.run"),
        30: (1, "python -m sekretar.worker"), 31: (1, r"node C:\x\frontend\node_modules\vite\bin\vite.js"),
        40: (1, "code sekretar/run.py"),
    }
    assert old_instances(processes, me=22) == [11, 30, 31]
    assert old_instances({}, me=22) == []


def test_не_пуска_половин_приложение(tmp_path: Path, monkeypatch, capsys) -> None:
    lock_path = tmp_path / "worker.lock"
    monkeypatch.setenv("SEKRETAR_WORKER_LOCK", str(lock_path))
    monkeypatch.setattr(run, "FRONTEND_PORT", 1)
    monkeypatch.setattr(run, "_processes", lambda: {77: (1, "python -m sekretar.run")})
    monkeypatch.setattr(run.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("пусна услуга")))
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    with socket.create_server(("127.0.0.1", 0)) as server:
        monkeypatch.setattr(run, "API_PORT", server.getsockname()[1])
        assert run.main() == 1
        out = capsys.readouterr().out
        assert "API" in out and " 77" in out and "работник" not in out
    # Само останал работник също е достатъчен; проверката не задържа ключалката.
    monkeypatch.setattr(run, "API_PORT", 1)
    held = single_instance(lock_path)
    assert "работник" in run.already_running(dict(os.environ))
    held.close()
    assert run.already_running(dict(os.environ)) is None
    single_instance(lock_path).close()
