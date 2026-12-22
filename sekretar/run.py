"""Пуска цялото приложение: API, работник и фронтенд в един прозорец.

``python -m sekretar.run`` (``start.cmd`` под Windows, ``start.sh`` под Linux) — спира се с Ctrl+C.
Настройките ``SEKRETAR_*`` се четат от ``.env`` в папката на проекта; вече
зададените в средата имат предимство. Услуга, чийто порт е зает, се прескача —
вероятно вече върви. Ако една услуга спре, другите продължават: чернова от
половин час не бива да се губи заради фронтенда.
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API_PORT = 8000
FRONTEND_PORT = 5173


def read_env(path: Path) -> dict[str, str]:
    """Редовете ``ИМЕ=стойност`` от ``.env``; коментарите (#) се прескачат."""
    if not path.exists():
        return {}
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip().removeprefix("export ")
        name, separator, value = line.partition("=")
        if not separator or line.startswith("#"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[name.strip()] = value
    return result


def port_taken(port: int) -> bool:
    """Слуша ли някой порта (vite слуша на ::1, uvicorn — на 127.0.0.1)."""
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return True
    return False


def _forward(name: str, process: subprocess.Popen[str]) -> None:
    for line in process.stdout:
        print(f"[{name}] {line.rstrip()}", flush=True)


def stop(process: subprocess.Popen[str]) -> None:
    """Спира процеса с децата му (работникът има дете, докато разпознава речта)."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        process.wait()
        return
    os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    env = {**read_env(ROOT / ".env"), **os.environ, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}

    commands: list[tuple[str, list[str], Path]] = []
    if port_taken(API_PORT):
        print(f"API: порт {API_PORT} е зает — вероятно вече върви.")
    else:
        commands.append(("api", [sys.executable, "-m", "uvicorn", "sekretar.api:app", "--port", str(API_PORT)], ROOT))
    commands.append(("работник", [sys.executable, "-m", "sekretar.worker"], ROOT))
    # vite директно през node — npm.cmd пита „Terminate batch job?“ при Ctrl+C.
    vite = ROOT / "frontend" / "node_modules" / "vite" / "bin" / "vite.js"
    node = shutil.which("node")
    if port_taken(FRONTEND_PORT):
        print(f"Фронтенд: порт {FRONTEND_PORT} е зает — вероятно вече върви.")
    elif node is None or not vite.exists():
        print("Фронтенд: липсва — инсталирайте Node.js и пуснете „npm install“ в папка frontend.")
    else:
        commands.append(("фронтенд", [node, str(vite), "--port", str(FRONTEND_PORT), "--strictPort"], ROOT / "frontend"))

    running: dict[str, subprocess.Popen[str]] = {}
    if os.name != "nt":  # услугите са в свои групи — затварянето на терминала ги спира оттук
        signal.signal(signal.SIGTERM, _interrupt)
        signal.signal(signal.SIGHUP, _interrupt)
    try:
        for name, command, cwd in commands:
            process = subprocess.Popen(
                command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                start_new_session=os.name != "nt",
            )
            running[name] = process
            threading.Thread(target=_forward, args=(name, process), daemon=True).start()

        url = f"http://localhost:{FRONTEND_PORT}"
        opened = False
        deadline = time.monotonic() + 60
        while running:
            for name, process in list(running.items()):
                if process.poll() is not None:
                    print(f"{name} спря (код {process.returncode}).", flush=True)
                    del running[name]
            if not opened and time.monotonic() < deadline and port_taken(API_PORT) and port_taken(FRONTEND_PORT):
                opened = True
                print(f"\nПриложението е на {url} — спиране с Ctrl+C.\n", flush=True)
                if not os.environ.get("SEKRETAR_NO_BROWSER"):
                    webbrowser.open(url)
            time.sleep(1)
        return 1
    except KeyboardInterrupt:
        print("Спиране…", flush=True)
        return 0
    finally:
        for process in running.values():
            stop(process)


if __name__ == "__main__":
    raise SystemExit(main())
