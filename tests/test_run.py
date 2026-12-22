"""Тестове за пускането на цялото приложение."""

import os
import socket
import subprocess
import sys
from pathlib import Path

from sekretar.run import port_taken, read_env, stop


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
