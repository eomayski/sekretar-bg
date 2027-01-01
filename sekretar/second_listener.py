"""Втори модел за реч (bgmasr-tiny), който чува записа независимо от bgmasr.

Не заменя bgmasr и не променя транскрипта: по него :mod:`sekretar.checks` прибира
несигурните думи, които и той е чул така, и показва числата, които е чул различно.
Върви на процесора (~2–3 минути за час запис) през библиотеката на TinyASR. Моделът и
библиотеката са в ``bgmasr-tiny/`` (``SEKRETAR_SECOND_ASR_DIR``), вж. README.
"""

from __future__ import annotations

import ctypes as C
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

MODEL_NAME = re.compile(r"bgmasr-tiny-v(\d+)-int(\d+)\.tzf")
VAD = "silero_vad.onnx"
LIBRARY = "tinyasr.dll" if sys.platform == "win32" else "libtinyasr.so"
# Звукът се чете на части: 8 часа наведнъж са ~2 GB памет.
_PART_S = 1200.0
_CHUNK = 160_000  # 10 секунди
_THREADS = 4  # с повече не е по-бързо


def model_dir() -> Path:
    return Path(os.environ.get("SEKRETAR_SECOND_ASR_DIR", "bgmasr-tiny"))


def version_of(name: str) -> tuple[int, int]:
    """Версия и битове — по тях версиите се подреждат."""
    found = MODEL_NAME.fullmatch(name)
    return (int(found[1]), int(found[2])) if found else (0, 0)


def models() -> list[str]:
    """Изтеглените версии, най-новата е първа."""
    return sorted((p.name for p in model_dir().glob("*.tzf") if MODEL_NAME.fullmatch(p.name)), key=version_of, reverse=True)


def pick(chosen: str | None) -> str | None:
    """Избраната версия, а без избор (или ако файлът вече го няма) — най-новата."""
    have = models()
    return chosen if chosen in have else next(iter(have), None)


def has_library() -> bool:
    return all((model_dir() / name).exists() for name in (VAD, LIBRARY))


def available() -> bool:
    return has_library() and bool(models())


def listen(path: str | Path, on_percent: Callable[[int], None] | None = None, model: str | None = None) -> list[dict[str, Any]]:
    """Думите (``word``, ``start``, ``end``), чути от втория модел.

    В отделен процес: при вътрешна грешка библиотеката спира целия процес.
    """
    name = pick(model)
    if name is None or not has_library():
        raise RuntimeError(f"моделът bgmasr-tiny го няма в папка „{model_dir()}“")
    with tempfile.TemporaryDirectory() as folder:
        output, errors = Path(folder) / "words.json", Path(folder) / "errors.txt"
        cmd = [sys.executable, "-X", "utf8", "-m", "sekretar.second_listener", str(model_dir() / name), str(path), str(output)]
        with open(errors, "w", encoding="utf-8") as err:
            with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, encoding="utf-8", errors="replace") as proc:
                for line in proc.stdout or ():
                    if on_percent and (found := re.match(r"ПРОЦЕНТ (\d+)$", line.strip())):
                        on_percent(int(found[1]))
        if proc.returncode:
            message = errors.read_text(encoding="utf-8", errors="replace").strip()[-500:]
            raise RuntimeError(message or f"код {proc.returncode}")
        return json.loads(output.read_text(encoding="utf-8"))


def check(model: Path) -> str | None:
    """Чете ли библиотеката този файл: None или грешката. Форматът може да се смени с нова версия."""
    cmd = [sys.executable, "-X", "utf8", "-m", "sekretar.second_listener", str(model)]
    try:
        done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except subprocess.TimeoutExpired:
        return "зареждането не завърши"
    return None if done.returncode == 0 else (done.stderr.strip()[-500:] or f"код {done.returncode}")


def _library(path: Path) -> C.CDLL:
    lib = C.CDLL(str(path))
    samples, handle, text, size = C.POINTER(C.c_float), C.c_void_p, C.c_char_p, C.c_size_t
    for name, result, arguments in (
        ("load_file", handle, [text, text, text, size]),
        ("set_threads", None, [handle, C.c_uint32]),
        ("file_new", handle, [handle, text, C.c_uint32, text, size]),
        ("file_push", None, [handle, samples, size]),
        ("file_finish", None, [handle]),
        ("file_next", text, [handle]),
    ):
        function = getattr(lib, f"tinyasr_{name}")
        function.restype, function.argtypes = result, arguments
    return lib


def _transcribe(model_path: str, path: str | None, on_percent: Callable[[int], None]) -> list[dict[str, Any]]:
    """Без ``path`` само зарежда модела и му дава секунда тишина."""
    import numpy as np

    from sekretar.transcribe import duration_of, load_audio

    folder = model_dir().resolve()
    lib = _library(folder / LIBRARY)
    error = C.create_string_buffer(512)

    def ready(handle: int | None) -> int:
        if not handle:
            raise RuntimeError(error.value.decode(errors="replace"))
        return handle

    model = ready(lib.tinyasr_load_file(str(Path(model_path).resolve()).encode(), str(folder / VAD).encode(), error, len(error)))
    lib.tinyasr_set_threads(model, _THREADS)
    file = ready(lib.tinyasr_file_new(model, b"bg", 0, error, len(error)))
    words: list[dict[str, Any]] = []

    def drain() -> None:
        while (piece := lib.tinyasr_file_next(file)) is not None:
            words.extend({"word": w["text"].strip(), "start": round(w["start"], 2), "end": round(w["end"], 2)}
                         for w in json.loads(piece) if w["text"].strip())

    if path is None:
        silence = np.zeros(16_000, dtype=np.float32)
        lib.tinyasr_file_push(file, silence.ctypes.data_as(C.POINTER(C.c_float)), len(silence))
        lib.tinyasr_file_finish(file)
        return []
    total, start, shown = duration_of(path), 0.0, -1
    while total - start > 0.1:
        audio = load_audio(path, start, _PART_S)
        for i in range(0, len(audio), _CHUNK):
            chunk = audio[i : i + _CHUNK]
            lib.tinyasr_file_push(file, chunk.ctypes.data_as(C.POINTER(C.c_float)), len(chunk))
            drain()
            percent = min(99, int(100 * (start + i / 16_000) / total))
            if percent != shown:
                shown = percent
                on_percent(percent)
        start += _PART_S
    lib.tinyasr_file_finish(file)
    drain()
    return words


def main() -> int:
    if len(sys.argv) == 2:
        _transcribe(sys.argv[1], None, lambda p: None)
        return 0
    model, path, output = sys.argv[1:4]
    words = _transcribe(model, path, lambda p: print(f"ПРОЦЕНТ {p}", flush=True))
    Path(output).write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
