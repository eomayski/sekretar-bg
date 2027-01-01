"""Библиотека с гласови отпечатъци и разпознаване на говорителите (стъпка 6).

Отпечатъкът е ECAPA ембединг (``speechbrain/spkrec-ecapa-voxceleb`` — същият
модел, който bgmasr ползва за разделянето по говорители), нормиран до дължина 1.

Разпознаването е по изказвания, а не по клъстери: diarization понякога слива
двама души в един клъстер (в тестовия запис глас 0 е и Кисьова, и човек,
който говори след като тя е излязла). Всяко изказване се сравнява с
библиотеката поотделно; име се приема само при достатъчна прилика И ясна
разлика спрямо втория кандидат. Иначе изказването остава с етикета на
клъстера и отива за ръчен преглед — никога не се присвоява автоматично.

Библиотеката е JSON файл (имената са лични данни — пазете я извън git)::

    {"Жана Кисьова": [{"източник": "...", "секунди": 20.0, "отпечатък": [...]}]}
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from sekretar.transcript import format_timestamp

SAMPLE_RATE: int = 16000
# Прозорец за ембединг: ECAPA е обучен на откъси от няколко секунди.
WINDOW_S: float = 8.0
MIN_SEGMENT_S: float = 1.5
MODEL = "speechbrain/spkrec-ecapa-voxceleb"
_MODEL_FILES = ("hyperparams.yaml", "embedding_model.ckpt", "mean_var_norm_emb.ckpt", "classifier.ckpt", "label_encoder.txt")


def _model_source() -> str:
    """Локалното копие на модела, ако е изтеглен: проверката в Hugging Face бави над минута."""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        folder = snapshot_download(MODEL, local_files_only=True)
    except LocalEntryNotFoundError:
        return MODEL
    return folder if all((Path(folder) / f).exists() for f in _MODEL_FILES) else MODEL


class Embedder:
    """ECAPA ембединги на CPU (видеокартата е заета от LLM-а)."""

    def __init__(self, device: str = "cpu") -> None:
        from speechbrain.inference.speaker import EncoderClassifier

        source = _model_source()
        self.model = EncoderClassifier.from_hparams(
            source=source, overrides={"pretrained_path": source}, run_opts={"device": device})

    def embed(self, audio: np.ndarray) -> np.ndarray:
        """Нормиран ембединг на един откъс 16 kHz моно."""
        import torch

        with torch.no_grad():
            wav = torch.from_numpy(np.ascontiguousarray(audio, dtype=np.float32))[None]
            e = self.model.encode_batch(wav)[0, 0].cpu().numpy().astype(np.float64)
        return e / (np.linalg.norm(e) + 1e-9)

    def embed_segments(self, audio: np.ndarray, spans: list[tuple[float, float]]) -> np.ndarray | None:
        """Среден нормиран ембединг на няколко отрязъка (по прозорци до ``WINDOW_S``)."""
        vectors: list[np.ndarray] = []
        weights: list[float] = []
        for start, end in spans:
            t = start
            while end - t >= MIN_SEGMENT_S:
                stop = min(end, t + WINDOW_S)
                vectors.append(self.embed(audio[int(t * SAMPLE_RATE) : int(stop * SAMPLE_RATE)]))
                weights.append(stop - t)
                t = stop
        if not vectors:
            return None
        mean = np.average(np.stack(vectors), axis=0, weights=weights)
        return mean / (np.linalg.norm(mean) + 1e-9)


def load_library(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Зарежда библиотеката (празна, ако файлът няма)."""
    path = Path(path)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_library(path: str | Path, library: dict[str, list[dict[str, Any]]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Първо във временен файл: прекъснат запис не бива да повреди библиотеката.
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(library, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    temporary.replace(path)


def library_matrix(library: dict[str, list[dict[str, Any]]]) -> tuple[list[str], np.ndarray]:
    """Имена и по един (среден, нормиран) отпечатък на човек."""
    names: list[str] = []
    rows: list[np.ndarray] = []
    for name, entries in library.items():
        vectors = np.array([e["отпечатък"] for e in entries], dtype=np.float64)
        weights = [e.get("секунди", 1.0) for e in entries]
        mean = np.average(vectors, axis=0, weights=weights)
        names.append(name)
        rows.append(mean / (np.linalg.norm(mean) + 1e-9))
    return names, np.stack(rows) if rows else np.zeros((0, 192))


def speech_spans(
    words: list[dict[str, Any]], speaker: int | str, max_seconds: float, min_span: float = 3.0
) -> list[tuple[float, float]]:
    """Най-дългите непрекъснати отрязъци реч на говорителя (за записване).

    Отрязък е поредица от думи на говорителя с паузи под 0.6 s; ползват се
    най-дългите, докато се съберат ``max_seconds``.
    """
    spans: list[tuple[float, float]] = []
    current: list[float] | None = None
    for word in words:
        if word.get("spk") != speaker:
            if current:
                spans.append((current[0], current[1]))
            current = None
            continue
        if current and word["start"] - current[1] < 0.6:
            current[1] = word["end"]
        else:
            if current:
                spans.append((current[0], current[1]))
            current = [word["start"], word["end"]]
    if current:
        spans.append((current[0], current[1]))
    chosen: list[tuple[float, float]] = []
    total = 0.0
    for start, end in sorted(spans, key=lambda s: s[0] - s[1]):
        if end - start < min_span or total >= max_seconds:
            continue
        end = min(end, start + (max_seconds - total))
        chosen.append((start, end))
        total += end - start
    return sorted(chosen)


@dataclass
class Разпознаване:
    """Резултат за едно изказване."""

    начало: float
    край: float
    клъстер: str
    име: str | None
    прилика: float
    разлика: float
    кандидат: str | None

    @property
    def сигурно(self) -> bool:
        return self.име is not None


def identify(
    embedder: Embedder,
    audio: np.ndarray,
    turns: list[dict[str, Any]],
    library: dict[str, list[dict[str, Any]]],
    min_score: float = 0.45,
    min_margin: float = 0.10,
) -> list[Разпознаване]:
    """Разпознава всяко изказване поотделно спрямо библиотеката."""
    names, matrix = library_matrix(library)
    results: list[Разпознаване] = []
    for turn in turns:
        cluster = str(turn["speaker"])
        e = embedder.embed_segments(audio, [(turn["start"], turn["end"])])
        if e is None or not names:
            results.append(Разпознаване(turn["start"], turn["end"], cluster, None, 0.0, 0.0, None))
            continue
        scores = matrix @ e
        order = np.argsort(-scores)
        best = float(scores[order[0]])
        second = float(scores[order[1]]) if len(order) > 1 else -1.0
        candidate = names[order[0]]
        ok = best >= min_score and best - second >= min_margin
        results.append(
            Разпознаване(turn["start"], turn["end"], cluster, candidate if ok else None,
                         round(best, 3), round(best - second, 3), candidate)
        )
    return results


def relabel(transcript: dict[str, Any], results: list[Разпознаване]) -> dict[str, Any]:
    """Транскрипт, в който сигурно разпознатите изказвания носят името като етикет.

    Несигурните остават с етикета на клъстера (``SPEAKER_03``), така че
    черновата ги показва като неизвестен глас за ръчен преглед.
    """
    out = dict(transcript)
    out["turns"] = []
    for turn, result in zip(transcript["turns"], results):
        new = dict(turn)
        if result.име:
            new["speaker"] = result.име
        else:
            new["speaker"] = f"SPEAKER_{int(turn['speaker']):02d}" if isinstance(turn["speaker"], int) else turn["speaker"]
        out["turns"].append(new)
    return out


def _load_audio(path: str) -> np.ndarray:
    from sekretar.transcribe import load_audio

    return load_audio(path)


def main(argv: list[str] | None = None) -> int:
    """Команден ред: enroll / enroll-from-transcript / identify / list."""
    parser = argparse.ArgumentParser(prog="python -m sekretar.voiceprints", description=__doc__.split("\n")[0])
    parser.add_argument("--library", required=True, metavar="LIBRARY.json")
    sub = parser.add_subparsers(dest="command", required=True)

    enroll = sub.add_parser("enroll", help="записва отпечатък от отделен запис (10–20 s реч)")
    enroll.add_argument("name")
    enroll.add_argument("audio", metavar="ЗАПИС")
    enroll.add_argument("--start", type=float, default=0.0)
    enroll.add_argument("--duration", type=float)

    from_tr = sub.add_parser("enroll-from-transcript", help="записва отпечатък от реч на клъстер в транскрипт")
    from_tr.add_argument("name")
    from_tr.add_argument("audio", metavar="ЗАПИС")
    from_tr.add_argument("transcript", metavar="TRANSCRIPT.json")
    from_tr.add_argument("--speaker", required=True, help="номер на клъстера в bgmasr (напр. 1)")
    from_tr.add_argument("--seconds", type=float, default=20.0)
    from_tr.add_argument("--before", type=float, help="само реч преди тази секунда")

    ident = sub.add_parser("identify", help="разпознава изказванията в транскрипт")
    ident.add_argument("audio", metavar="ЗАПИС")
    ident.add_argument("transcript", metavar="TRANSCRIPT.json")
    ident.add_argument("-o", "--output", required=True, metavar="OUT.json", help="транскрипт с имена")
    ident.add_argument("--min-score", type=float, default=0.45)
    ident.add_argument("--min-margin", type=float, default=0.10)

    sub.add_parser("list", help="показва библиотеката")
    windows = sub.add_parser("windows", help="отпечатъците на откъсите като JSON (ползва го приложението)")
    windows.add_argument("audio", metavar="ЗАПИС")
    windows.add_argument("--spans", default="", help="начало-край,… в секунди; без тях — речта в целия запис")
    turns = sub.add_parser("turns", help="чий е гласът във всяко изказване; отрязъците са JSON на входа (ползва го приложението)")
    turns.add_argument("audio", metavar="ЗАПИС")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    library = load_library(args.library)
    if args.command == "list":
        for name, entries in library.items():
            total = sum(e.get("секунди", 0) for e in entries)
            print(f"{name}: {len(entries)} записа, {total:.0f} s")
        return 0

    if args.command == "windows":
        from sekretar.voice_samples import speech_windows

        spans = [tuple(float(x) for x in s.split("-")) for s in args.spans.split(",") if s]
        print(json.dumps(speech_windows(args.audio, spans)))
        return 0

    if args.command == "turns":
        from sekretar.redo_speakers import compare

        for result in compare(args.audio, json.load(sys.stdin), args.library):
            print("@" + json.dumps(result, ensure_ascii=False), flush=True)
        return 0

    embedder = Embedder()
    audio = _load_audio(args.audio)
    if args.command in ("enroll", "enroll-from-transcript"):
        if args.command == "enroll":
            end = args.start + args.duration if args.duration else len(audio) / SAMPLE_RATE
            spans = [(args.start, end)]
        else:
            data = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
            words = [w for w in data["words"] if args.before is None or w["end"] <= args.before]
            speaker: int | str = int(args.speaker) if args.speaker.isdigit() else args.speaker
            spans = speech_spans(words, speaker, args.seconds)
        e = embedder.embed_segments(audio, spans)
        if e is None:
            print("Няма достатъчно реч за отпечатък.", file=sys.stderr)
            return 1
        seconds = round(sum(b - a for a, b in spans), 1)
        source = f"{Path(args.audio).name} " + ", ".join(
            f"{format_timestamp(a)}–{format_timestamp(b)}" for a, b in spans[:6]
        )
        library.setdefault(args.name, []).append({"източник": source, "секунди": seconds, "отпечатък": e.round(6).tolist()})
        save_library(args.library, library)
        print(f"{args.name}: записани {seconds} s ({len(spans)} отрязъка).")
        return 0

    data = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
    results = identify(embedder, audio, data["turns"], library, args.min_score, args.min_margin)
    Path(args.output).write_text(json.dumps(relabel(data, results), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for r in results:
        mark = r.име or f"?? (най-близо {r.кандидат})"
        print(f"[{format_timestamp(r.начало)}] клъстер {r.клъстер} → {mark}  прилика {r.прилика:.2f}, разлика {r.разлика:.2f}")
    unsure = [r for r in results if not r.сигурно]
    print(f"Сигурни: {len(results) - len(unsure)}, за ръчен преглед: {len(unsure)}.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
