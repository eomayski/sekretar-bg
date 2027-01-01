"""Говорителите на готово заседание наново — по гласовите проби, без ново разпознаване на речта.

Нужно е, когато човек получи проба след заседанието или когато два гласа са в един
клъстер (на ВАдвС 26.11.2026 Жана Кисьова излезе като Славяна Младенова). Нищо не се
сменя само: сравнението дава предложения, а избраните от секретаря влизат в транскрипта
и в нова редакция на протокола. Текстът на изказванията не се променя.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel

from sekretar.schema import Изказване, Протокол
from sekretar.transcript import Transcript, Turn, Word, format_timestamp, parse_timestamp
from sekretar.voice_samples import _split
from sekretar.voiceprints import MIN_SEGMENT_S, SAMPLE_RATE, WINDOW_S, library_matrix, load_library

MIN_SCORE, MIN_MARGIN = 0.45, 0.10  # както при voiceprints.identify
# От дълго изказване стига толкова реч, взета равномерно от цялото.
_MAX_S = 64.0


class Промяна(BaseModel):
    """Предложение за едно изказване от транскрипта."""

    начало: float
    край: float
    сега: str
    предложено: str
    прилика: float
    текст: str
    # Когато в изказването се чуват уверено и други хора.
    гласове: list[str] = []


class Избор(BaseModel):
    """Предложение, което секретарят приема."""

    начало: float
    сега: str
    предложено: str


def speech_of(words: list[Word], turn: Turn) -> list[tuple[float, float]]:
    """Отрязъци с думи от изказването — без паузите и музиката в почивките."""
    own = [w for w in words if turn.start - 0.01 <= w.start < turn.end and any(c.isalnum() for c in w.word)]
    pieces = [(p[0].start, p[-1].end) for p in _split(own) if p[-1].end - p[0].start >= MIN_SEGMENT_S]
    if sum(b - a for a, b in pieces) <= _MAX_S:
        return pieces
    # Равномерно: при еднаква стъпка се взима и началото, и краят на изказването.
    count = max(1, int(_MAX_S / (sum(b - a for a, b in pieces) / len(pieces))))
    return [pieces[i] for i in sorted({round(k) for k in np.linspace(0, len(pieces) - 1, count)})]


def judge(vectors: np.ndarray, weights: list[float], names: list[str], matrix: np.ndarray) -> dict[str, Any]:
    """Чий е гласът; име само при достатъчна прилика и ясна разлика спрямо втория."""
    def best(vector: np.ndarray) -> tuple[str, float, float]:
        scores = matrix @ vector
        order = np.argsort(-scores)
        second = float(scores[order[1]]) if len(order) > 1 else -1.0
        return names[order[0]], float(scores[order[0]]), float(scores[order[0]]) - second

    mean = np.average(vectors, axis=0, weights=weights)
    name, score, margin = best(mean / (np.linalg.norm(mean) + 1e-9))
    heard = {name}
    for vector, weight in zip(vectors, weights):
        if weight >= 3.0:  # къс откъс дава неустойчив отпечатък
            who, s, m = best(vector)
            if s >= MIN_SCORE and m >= MIN_MARGIN:
                heard.add(who)
    return {"име": name if score >= MIN_SCORE and margin >= MIN_MARGIN else None, "кандидат": name,
            "прилика": round(score, 3), "разлика": round(margin, 3), "гласове": sorted(heard) if len(heard) > 1 else []}


def compare(audio: str, turns: list[list[list[float]]], library: str, embedder: Any = None) -> Any:
    """Резултат за всяко изказване подред (изпълнява се в отделния процес)."""
    from sekretar.transcribe import load_audio
    from sekretar.voiceprints import Embedder

    names, matrix = library_matrix(load_library(library))
    embedder = embedder or Embedder()
    for spans in turns:
        vectors, weights = [], []
        # Едно четене на файла за близки отрязъци; далечните се четат поотделно.
        near = bool(spans) and spans[-1][1] - spans[0][0] <= 180
        whole = load_audio(audio, spans[0][0], spans[-1][1] - spans[0][0]) if near else None
        for start, end in spans:
            clip = (whole[int((start - spans[0][0]) * SAMPLE_RATE): int((end - spans[0][0]) * SAMPLE_RATE)]
                    if whole is not None else load_audio(audio, start, end - start))
            for i in range(0, len(clip), int(WINDOW_S * SAMPLE_RATE)):
                window = clip[i: i + int(WINDOW_S * SAMPLE_RATE)]
                if len(window) >= MIN_SEGMENT_S * SAMPLE_RATE:
                    vectors.append(embedder.embed(window))
                    weights.append(len(window) / SAMPLE_RATE)
        yield judge(np.stack(vectors), weights, names, matrix) if vectors else None


def compare_apart(audio: str, transcript: Transcript, library: Path,
                  on_part: Callable[[int, int], None] | None = None) -> list[dict[str, Any]]:
    """Сравнява всички изказвания в отделен процес: моделът държи ~750 MB, които трябват на LLM-а."""
    turns = [speech_of(transcript.words, t) for t in transcript.turns]
    cmd = [sys.executable, "-X", "utf8", "-m", "sekretar.voiceprints", "--library", str(library), "turns", audio]
    results: list[dict[str, Any]] = []
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          encoding="utf-8", errors="replace") as proc:
        try:
            proc.stdin.write(json.dumps(turns))
            proc.stdin.close()
            for line in proc.stdout:
                if line.startswith("@"):  # библиотеките също пишат в изхода
                    turn, found = transcript.turns[len(results)], json.loads(line[1:])
                    results.append({"начало": turn.start, "край": turn.end, "клъстер": turn.speaker,
                                    **(found or {"име": None, "кандидат": None, "прилика": 0.0, "разлика": 0.0, "гласове": []})})
                    if on_part is not None:
                        on_part(len(results), len(turns))
        except BaseException:
            proc.kill()
            raise
    if proc.returncode or len(results) != len(turns):
        raise ValueError("Гласовете не можаха да се сравнят. Проверете дали записът е на мястото си и опитайте отново.")
    return results


def changes(transcript: Transcript, results: list[dict[str, Any]]) -> list[Промяна]:
    """Къде гласът уверено е на друг, а не на записания човек."""
    found = {r["начало"]: r for r in results}
    result = []
    for turn in transcript.turns:
        r = found.get(turn.start)
        # Разделено или слято след сравнението изказване не е същото — за него резултатът не важи.
        if r and abs(r["край"] - turn.end) < 0.01 and turn.text.strip() and r["име"] and r["име"] != turn.speaker:
            result.append(Промяна(начало=turn.start, край=turn.end, сега=turn.speaker, предложено=r["име"],
                                  прилика=r["прилика"], текст=turn.text[:200], гласове=r.get("гласове") or []))
    return result


def rename_turns(transcript: Transcript, chosen: list[Избор]) -> Transcript:
    """Транскрипт с избраните имена; текстът, думите и времената остават."""
    names = {(c.начало, c.сега): c.предложено for c in chosen}
    return transcript.model_copy(update={"turns": [
        t.model_copy(update={"speaker": names.get((t.start, t.speaker), t.speaker)}) for t in transcript.turns]})


def _covered(statement: Изказване, until: float, turns: list[Turn]) -> list[int]:
    """Номерата на изказванията от транскрипта, от които е съставено ``statement``."""
    time = parse_timestamp(statement.час)
    if time is None:
        return []
    own = [i for i, t in enumerate(turns)
           if t.speaker == statement.говорител and int(t.start) <= time and t.end >= time]
    if not own:
        return []
    first = max(own, key=lambda i: turns[i].start)
    result = [first]
    # Черновата събира поредните изказвания на един човек под часа на първото.
    for i in range(first + 1, len(turns)):
        if turns[i].start >= until or (turns[i].text.strip() and turns[i].speaker != statement.говорител):
            break
        if turns[i].text.strip():
            result.append(i)
    return result


def rename_statements(протокол: Протокол, before: Transcript, after: Transcript) -> tuple[Протокол, int, list[str]]:
    """Протоколът с новите говорители, колко изказвания са сменени и предупрежденията.

    Говорител, когото секретарят вече е сменил, не съвпада с транскрипта и остава."""
    result = протокол.model_copy(deep=True)
    statements = [(точка, и) for точка in result.точки for и in точка.изказвания]
    times = sorted(t for _, и in statements if (t := parse_timestamp(и.час)) is not None)
    changed, warnings = 0, []
    for точка, и in statements:
        time = parse_timestamp(и.час)
        until = next((t for t in times if time is not None and t > time), float("inf"))
        covered = _covered(и, until, before.turns)
        names = [after.turns[i].speaker for i in covered]
        if not names or set(names) == {и.говорител}:
            continue
        old = и.говорител
        if names[0] != old:
            и.говорител = names[0]
            changed += 1
        other = next((i for i, name in zip(covered, names) if name != names[0]), None)
        if other is not None:
            warnings.append(
                f"Точка {точка.номер}, изказване [{и.час}]: от [{format_timestamp(before.turns[other].start)}] говори "
                f"{after.turns[other].speaker}, а е записано като едно изказване на {и.говорител} — разделете го.")
    return result, changed, warnings
