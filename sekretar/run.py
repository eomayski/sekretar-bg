"""Пуска цялото приложение: API, работник и фронтенд в един прозорец.

``python -m sekretar.run`` (``start.cmd`` под Windows, ``start.sh`` под Linux) — спира се с Ctrl+C.
Настройките ``SEKRETAR_*`` се четат от ``.env`` в папката на проекта; вече
зададените в средата имат предимство. Ако старо копие още върви, не се пуска нищо:
нов фронтенд към старо API дава объркващи грешки („Not Found“). Ако една услуга
спре по-късно, другите продължават: чернова от половин час не бива да се губи
заради фронтенда.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from sekretar.recovery import RESTART_CODE
from sekretar.worker import single_instance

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


# Процесите на приложението: пускането, API-то, работникът и фронтендът.
_OURS_RE = re.compile(
    r"-m\s+sekretar\.(run|worker)\b|-m\s+uvicorn\s+sekretar\.api\b|frontend[\\/]node_modules[\\/].*\bvite\b"
)


def _processes() -> dict[int, tuple[int, str]]:
    """Всички процеси: номер → (родител, команда). Празно, ако системата не ги даде."""
    try:
        if os.name == "nt":
            script = (
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process | "
                "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress"
            )
            answer = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                                    capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            return {p["ProcessId"]: (p["ParentProcessId"], p["CommandLine"] or "") for p in json.loads(answer.stdout)}
        answer = subprocess.run(["ps", "-eo", "pid=,ppid=,args="], capture_output=True, text=True, timeout=30)
        rows = (line.split(None, 2) for line in answer.stdout.splitlines())
        return {int(r[0]): (int(r[1]), r[2]) for r in rows if len(r) == 3}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def old_instances(processes: dict[int, tuple[int, str]], me: int) -> list[int]:
    """Най-горните процеси на вече пуснато приложение, без текущото пускане."""
    mine = set()
    pid = me
    while pid in processes and pid not in mine:
        mine.add(pid)
        pid = processes[pid][0]
    ours = {p for p, (_, command) in processes.items() if p not in mine and _OURS_RE.search(command)}
    return sorted(p for p in ours if processes[p][0] not in ours)


def already_running(env: dict[str, str]) -> str | None:
    """Съобщение защо приложението не може да се пусне; None, ако всичко е свободно."""
    taken = [f"{name} (порт {port})" for name, port in (("API", API_PORT), ("фронтенд", FRONTEND_PORT))
             if port_taken(port)]
    lock = single_instance(ROOT / env.get("SEKRETAR_WORKER_LOCK", "data/worker.lock"))
    if lock is None:
        taken.append("работник")
    else:
        lock.close()  # освобождава го за работника, който предстои да се пусне
    if not taken:
        return None
    lines = [f"Не пускам нищо — вече върви: {', '.join(taken)}."]
    if old := old_instances(_processes(), os.getpid()):
        command = "taskkill /T /F /PID" if os.name == "nt" else "kill"
        lines += [
            "Това е по-рано пуснато копие на приложението. Спрете го с Ctrl+C в неговия прозорец",
            "или, ако не го намирате, с командата (прекъсва и започнатата задача):",
            *(f"    {command} {pid}" for pid in old),
            "След това пуснете отново.",
        ]
    else:
        lines.append("Не е копие на приложението, а друга програма. Затворете я и пуснете отново.")
    return "\n".join(lines)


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
    env = {**read_env(ROOT / ".env"), **os.environ, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1",
           "SEKRETAR_SUPERVISED": "1"}

    if (reason := already_running(env)) is not None:
        print(reason, flush=True)
        return 1

    commands: list[tuple[str, list[str], Path]] = [
        ("api", [sys.executable, "-m", "uvicorn", "sekretar.api:app", "--port", str(API_PORT)], ROOT),
        ("работник", [sys.executable, "-m", "sekretar.worker"], ROOT),
    ]
    # vite директно през node — npm.cmd пита „Terminate batch job?“ при Ctrl+C.
    vite = ROOT / "frontend" / "node_modules" / "vite" / "bin" / "vite.js"
    node = shutil.which("node")
    if node is None or not vite.exists():
        print("Фронтенд: липсва — инсталирайте Node.js и пуснете „npm install“ в папка frontend.")
    else:
        commands.append(("фронтенд", [node, str(vite), "--port", str(FRONTEND_PORT), "--strictPort"], ROOT / "frontend"))

    # Преди API-то: то може да добави колони в базата.
    copy = [sys.executable, "-m", "sekretar.backup", "--only"]
    try:
        subprocess.run([*copy, "local"], cwd=ROOT, env=env, stdin=subprocess.DEVNULL, timeout=120)
    except subprocess.TimeoutExpired:
        print("Резервно копие: не стана за 2 минути, продължавам без него.", flush=True)

    running: dict[str, subprocess.Popen[str]] = {}
    second: subprocess.Popen[str] | None = None
    if os.name != "nt":  # услугите са в свои групи — затварянето на терминала ги спира оттук
        signal.signal(signal.SIGTERM, _interrupt)
        signal.signal(signal.SIGHUP, _interrupt)

    def start(name: str, command: list[str], cwd: Path = ROOT) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
        )
        threading.Thread(target=_forward, args=(name, process), daemon=True).start()
        return process

    try:
        for name, command, cwd in commands:
            running[name] = start(name, command, cwd)
        # Втората папка е отделно: първото копиране на записите отнема минути.
        second = start("копие", [*copy, "second"])

        url = f"http://localhost:{FRONTEND_PORT}"
        opened = False
        deadline = time.monotonic() + 60
        while running:
            if (api := running.get("api")) and api.poll() == RESTART_CODE:
                print("Рестартиране…", flush=True)
                for name, command, cwd in commands:
                    if name == "фронтенд" and name in running:
                        continue  # страницата чака API-то да се върне
                    if name in running:
                        stop(running[name])
                    running[name] = start(name, command, cwd)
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
        for process in (*running.values(), *([second] if second else [])):
            stop(process)


if __name__ == "__main__":
    raise SystemExit(main())
