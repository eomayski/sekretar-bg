"""Гласови проби от приложението: микрофон, файл или откъси от заседание.

Библиотеката е тази на :mod:`sekretar.voiceprints`. Грешна проба води до
грешни имена в протокола, затова преди запис откъсите се сравняват помежду си,
с досегашните проби на човека и с гласовете на останалите.

Моделът работи в отделен процес: държи ~750 MB памет, а тя трябва на LLM-а.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from sekretar.transcript import Transcript, Word
from sekretar.voiceprints import MIN_SEGMENT_S, SAMPLE_RATE, WINDOW_S, load_library, save_library

MIN_SPEECH_S = 8.0
MAX_SPEECH_S = 60.0
# Мерено върху заседанията на САС и ВАдвС (21 гласа). В един запис откъсите на
# един човек си приличат поне 0,53, а смесена проба пада под 0,48 в 99 % от
# случаите. Между два записа: същият човек 0,53–0,76, друг — до 0,47.
SAME_RECORDING = 0.48
SAME_PERSON = 0.45
# Най-близките двама различни души в един запис са 0,56.
OTHER_PERSON = 0.57
# Качен файл: гледат се първите десет минути.
_MAX_FILE_S = 600.0
_PAUSE_S = 0.8
_PIECE_S = 12.0
_MIN_PIECE_S = 4.0
_PIECES = 8

_lock = threading.Lock()


class Doubtful(ValueError):
    """Пробата е годна, но има съмнение чий е гласът — решава човек."""


@dataclass
class Откъс:
    начало: float
    край: float
    текст: str
    увереност: float


# --- Откъси от заседание --------------------------------------------------


def _split(words: list[Word]) -> list[list[Word]]:
    """Непрекъсната реч на части до ``_PIECE_S``. Почивките с музика имат паузи и отпадат."""
    pieces: list[list[Word]] = []
    for word in words:
        last = pieces[-1] if pieces else None
        if last and word.start - last[-1].end < _PAUSE_S and word.end - last[0].start <= _PIECE_S:
            last.append(word)
        else:
            pieces.append([word])
    return pieces


def pieces_by_speaker(transcript: Transcript) -> dict[str, tuple[float, list[Откъс]]]:
    """Говорител → (секунди реч, най-добрите откъси по реда на записа)."""
    words = sorted(transcript.words, key=lambda w: w.start)
    starts = np.array([w.start for w in words])
    seconds: dict[str, float] = defaultdict(float)
    found: dict[str, list[Откъс]] = defaultdict(list)
    for turn in transcript.turns:
        low, high = np.searchsorted(starts, [turn.start - 0.01, turn.end])
        others = [t for t in transcript.turns
                  if t.speaker != turn.speaker and t.start < turn.end and t.end > turn.start]
        found[turn.speaker]  # и без откъси говорителят се показва
        for piece in _split(words[low:high]):
            start, end = piece[0].start, piece[-1].end
            seconds[turn.speaker] += end - start
            spoken = [w for w in piece if any(c.isalnum() for c in w.word)]
            if end - start < _MIN_PIECE_S or len(spoken) < end - start:
                continue
            if any(t.start < end and t.end > start for t in others):  # говорят заедно
                continue
            confidence = float(np.mean([w.conf if w.conf is not None else 1.0 for w in spoken]))
            found[turn.speaker].append(Откъс(start, end, " ".join(w.word for w in piece), confidence))
    result = {}
    for speaker in sorted(found, key=lambda s: -seconds[s]):
        best = sorted(found[speaker], key=lambda p: -(p.край - p.начало) * p.увереност)[:_PIECES]
        result[speaker] = (seconds[speaker], sorted(best, key=lambda p: p.начало))
    return result


# --- Отпечатък ------------------------------------------------------------


def speech_in(audio: np.ndarray) -> list[tuple[float, float]]:
    """Отрязъците с реч по силата на звука; тишината би размила отпечатъка."""
    size = int(0.03 * SAMPLE_RATE)
    frames = audio[: len(audio) // size * size].reshape(-1, size)
    if not len(frames):
        return []
    level = 20 * np.log10(np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1)) + 1e-9)
    loud = np.flatnonzero(level > max(np.percentile(level, 95) - 30, -55))
    spans: list[list[float]] = []
    for i in loud:
        start, end = i * 0.03, (i + 1) * 0.03
        if spans and start - spans[-1][1] < 0.5:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    return [(a, b) for a, b in spans if b - a >= MIN_SEGMENT_S]


def speech_windows(path: str | Path, spans: list[tuple[float, float]]) -> dict[str, Any]:
    """Отпечатък на всеки прозорец реч (изпълнява се в отделния процес)."""
    from sekretar.transcribe import load_audio
    from sekretar.voiceprints import Embedder

    if spans:
        clips = [load_audio(path, a, b - a) for a, b in spans]
    else:
        audio = load_audio(path, duration=_MAX_FILE_S)
        clips = [audio[int(a * SAMPLE_RATE): int(b * SAMPLE_RATE)] for a, b in speech_in(audio)]
    windows: list[np.ndarray] = []
    total = 0.0
    for clip in clips:
        for i in range(0, len(clip), int(WINDOW_S * SAMPLE_RATE)):
            window = clip[i: i + int(WINDOW_S * SAMPLE_RATE)]
            seconds = len(window) / SAMPLE_RATE
            if seconds >= MIN_SEGMENT_S and total < MAX_SPEECH_S:
                windows.append(window)
                total += seconds
    if total < MIN_SPEECH_S:
        return {"секунди": round(total, 1), "тежести": [], "отпечатъци": []}
    embedder = Embedder()
    return {"секунди": round(total, 1), "тежести": [len(w) / SAMPLE_RATE for w in windows],
            "отпечатъци": [embedder.embed(w).round(6).tolist() for w in windows]}


def _windows_apart(path: Path, spans: list[tuple[float, float]]) -> dict[str, Any]:
    cmd = [sys.executable, "-X", "utf8", "-m", "sekretar.voiceprints", "--library", "-", "windows", str(path)]
    if spans:
        cmd += ["--spans", ",".join(f"{a:.2f}-{b:.2f}" for a, b in spans)]
    try:
        proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=300)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Обработката на гласа продължи твърде дълго. Опитайте отново.") from exc
    if proc.returncode:
        error = proc.stderr.strip().splitlines()[-1:] or ["неизвестна грешка"]
        raise ValueError(f"Звукът не може да се обработи: {error[0]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _mean(vectors: np.ndarray, weights: list[float]) -> np.ndarray:
    mean = np.average(vectors, axis=0, weights=weights)
    return mean / (np.linalg.norm(mean) + 1e-9)


def _person(entries: list[dict[str, Any]]) -> np.ndarray:
    return _mean(np.array([e["отпечатък"] for e in entries]), [e.get("секунди", 1.0) for e in entries])


def doubts(windows: np.ndarray, weights: list[float], name: str, library: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Защо пробата може да не е на ``name``."""
    result = []
    # Къс прозорец дава неустойчив отпечатък — не доказва друг глас.
    long = [i for i, w in enumerate(weights) if w >= 3.0]
    apart = [i for i in long if len(long) > 1 and
             windows[i] @ _mean(np.delete(windows, i, 0), [w for j, w in enumerate(weights) if j != i]) < SAME_RECORDING]
    if apart:
        result.append("В пробата изглежда говори повече от един човек.")
    print_ = _mean(windows, weights)
    if library.get(name) and print_ @ _person(library[name]) < SAME_PERSON:
        result.append(f"Гласът не прилича на досегашните проби на {name}.")
    others = [(float(print_ @ _person(entries)), other) for other, entries in library.items() if other != name and entries]
    if others and max(others)[0] >= OTHER_PERSON:
        result.append(f"Гласът много прилича на {max(others)[1]}.")
    return result


# --- Библиотека -----------------------------------------------------------


def _id(entry: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(entry["отпечатък"]).encode()).hexdigest()[:16]


def _load(library: Path) -> dict[str, list[dict[str, Any]]]:
    try:
        return load_library(library)
    except ValueError as exc:
        raise ValueError(f"Библиотеката с гласове е повредена: {library}") from exc


def listing(library: Path) -> dict[str, list[dict[str, Any]]]:
    """Човек → пробите му, без отпечатъците (те са биометрични данни)."""
    try:
        data = _load(library)
    except ValueError:  # както в списъка с организации — страницата се отваря
        return {}
    return {name: [{"id": _id(e), "source": e.get("източник", ""), "seconds": e.get("секунди", 0.0)} for e in entries]
            for name, entries in data.items()}


def add(library: Path, name: str, audio: Path, spans: list[tuple[float, float]], source: str, force: bool = False) -> None:
    """Добавя проба; :class:`Doubtful`, ако гласът е съмнителен и не е ``force``."""
    result = _windows_apart(audio, spans)
    if not result["отпечатъци"]:
        seconds = f"{result['секунди']:.0f}"
        raise ValueError(f"Чуват се само {seconds} s реч, а трябват поне {MIN_SPEECH_S:.0f}. Най-добре са 15–20.")
    windows, weights = np.array(result["отпечатъци"]), result["тежести"]
    with _lock:
        data = _load(library)
        if not force and (found := doubts(windows, weights, name, data)):
            raise Doubtful(" ".join(found))
        data.setdefault(name, []).append(
            {"източник": source, "секунди": result["секунди"], "отпечатък": _mean(windows, weights).round(6).tolist()})
        save_library(library, data)


def remove(library: Path, sample_id: str) -> bool:
    with _lock:
        data = _load(library)
        for name, entries in data.items():
            kept = [e for e in entries if _id(e) != sample_id]
            if len(kept) < len(entries):
                if kept:
                    data[name] = kept
                else:
                    del data[name]
                save_library(library, data)
                return True
    return False
