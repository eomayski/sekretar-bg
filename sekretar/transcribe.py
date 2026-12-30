"""Разпознаване на реч от запис на заседание (стъпки 1–2 от pipeline-а).

Вход: аудио или видео файл. ffmpeg декодира звука, ``soxr`` го превзема
до 16 kHz моно (така, както го прави и bgmasr), после bgmasr връща текст,
думи с тайминг и изказвания по говорители.

Изход: JSON във формата на bgmasr (``text``, ``words``, ``turns``), който се
чете с :func:`sekretar.transcript.load_transcript`, и по желание SRT.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE: int = 16000

# Ключове от резултата на bgmasr, които са само за вътрешна употреба и
# правят JSON файла излишно голям.
_INTERNAL_KEYS: tuple[str, ...] = ("lm_input", "segments")


def find_ffmpeg() -> str:
    """Връща пътя до ffmpeg: от ``PATH`` или от пакета ``imageio-ffmpeg``."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError as exc:
        raise RuntimeError(
            "Не е намерен ffmpeg. Инсталирайте го или: pip install imageio-ffmpeg"
        ) from exc
    return imageio_ffmpeg.get_ffmpeg_exe()


def _source_rate(ffmpeg: str, path: Path) -> int:
    """Честотата на дискретизация на първия аудио поток (по изхода на ffmpeg -i)."""
    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-i", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    for line in probe.stderr.splitlines():
        if "Audio:" in line:
            for part in line.split(","):
                part = part.strip()
                if part.endswith(" Hz"):
                    return int(part.removesuffix(" Hz"))
    raise ValueError(f"Във файла няма аудио поток: {path}")


def duration_of(path: str | Path) -> float:
    """Дължината на записа в секунди."""
    proc = subprocess.run([find_ffmpeg(), "-nostdin", "-i", str(path)], capture_output=True)
    found = re.search(r"Duration: (\d+):(\d+):([\d.]+)", proc.stderr.decode(errors="replace"))
    if not found:
        raise ValueError(f"Не може да се прочете дължината на {path}")
    return int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])


def load_audio(
    path: str | Path, start: float | None = None, duration: float | None = None
) -> np.ndarray:
    """Декодира звука от ``path`` като 16 kHz моно ``float32``.

    ``start`` и ``duration`` (в секунди) изрязват част от записа.
    """
    import soxr

    path = Path(path)
    ffmpeg = find_ffmpeg()
    rate = _source_rate(ffmpeg, path)
    cmd = [ffmpeg, "-v", "error", "-nostdin"]
    if start is not None:
        cmd += ["-ss", str(start)]
    if duration is not None:
        cmd += ["-t", str(duration)]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-f", "f32le", "pipe:1"]
    proc = subprocess.run(cmd, capture_output=True)
    samples = np.frombuffer(proc.stdout, dtype=np.float32)
    if proc.returncode or not len(samples):
        error = proc.stderr.decode(errors="replace")[-300:]
        raise ValueError(f"Не може да се прочете звукът от {path}: {error}")
    if rate == SAMPLE_RATE:
        return samples.copy()
    return soxr.resample(samples, rate, SAMPLE_RATE, quality="VHQ").astype(np.float32)


def shift_times(result: dict[str, Any], offset: float) -> None:
    """Измества всички времена в резултата с ``offset`` секунди (на място)."""
    if not offset:
        return
    for key in ("words", "turns"):
        for item in result.get(key, []):
            item["start"] = round(item["start"] + offset, 2)
            item["end"] = round(item["end"] + offset, 2)


def transcribe(
    path: str | Path,
    model_dir: str | Path = "bgmasr",
    *,
    start: float | None = None,
    duration: float | None = None,
    speakers: bool = True,
    lm: bool = True,
    device: str | None = None,
    batch_s: float = 120.0,
) -> dict[str, Any]:
    """Разпознава записа и връща резултата на bgmasr.

    Времената са спрямо началото на целия файл, дори при ``start``.
    ``batch_s=120`` намалява паметта на видеокартата (CLAUDE.md: 8 GB VRAM).
    """
    from bgmasr import BgASR

    audio = load_audio(path, start, duration)
    asr = BgASR.from_pretrained(str(model_dir), device=device, batch_s=batch_s, lm=lm)
    began = time.time()
    result = asr.transcribe(audio, sr=SAMPLE_RATE, speakers=speakers, lm=lm)
    result["total_s"] = round(time.time() - began, 2)
    for key in _INTERNAL_KEYS:
        result.pop(key, None)
    shift_times(result, start or 0.0)
    if start:
        result["offset_s"] = start
    return result


def transcribe_apart(
    path: str | Path, model_dir: str | Path = "bgmasr", device: str | None = None
) -> dict[str, Any]:
    """Като :func:`transcribe`, но в отделен процес.

    PyTorch държи част от видеокартата, докато процесът му е жив, а след
    разпознаването тя трябва цялата на LLM-а.
    """
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "transcript.json"
        cmd = [sys.executable, "-X", "utf8", "-m", "sekretar.transcribe", str(path),
               "-o", str(output), "--model", str(model_dir)]
        if device:
            cmd += ["--device", device]
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              encoding="utf-8", errors="replace")
        if proc.returncode:
            raise RuntimeError(f"Разпознаването на речта не успя: {proc.stderr.strip()[-1000:]}")
        return json.loads(output.read_text(encoding="utf-8"))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m sekretar.transcribe",
        description="Разпознава реч от аудио/видео запис с bgmasr и записва JSON (и SRT).",
    )
    parser.add_argument("input", metavar="ЗАПИС", help="аудио или видео файл")
    parser.add_argument(
        "-o",
        "--output",
        required=True,
        metavar="OUT.json",
        help="път за резултатния JSON файл",
    )
    parser.add_argument("--srt", metavar="OUT.srt", help="запиши и SRT субтитри")
    parser.add_argument("--model", default="bgmasr", help="папка с модела bgmasr")
    parser.add_argument("--start", type=float, help="начало на откъса в секунди")
    parser.add_argument("--duration", type=float, help="дължина на откъса в секунди")
    parser.add_argument("--device", help="cuda или cpu (по подразбиране — автоматично)")
    parser.add_argument(
        "--batch-s", type=float, default=120.0, help="размер на пакета в секунди"
    )
    parser.add_argument(
        "--no-speakers", action="store_true", help="без разделяне по говорители"
    )
    parser.add_argument("--no-lm", action="store_true", help="без езиковия модел KenLM")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Команден ред: запис -> JSON (и SRT) с транскрипт."""
    from sekretar.transcript import Transcript, to_srt

    args = _build_parser().parse_args(argv)
    try:
        result = transcribe(
            args.input,
            args.model,
            start=args.start,
            duration=args.duration,
            speakers=not args.no_speakers,
            lm=not args.no_lm,
            device=args.device,
            batch_s=args.batch_s,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Грешка при разпознаването: {exc}", file=sys.stderr)
        return 1

    Path(args.output).write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    if args.srt:
        if result.get("turns"):
            srt = to_srt(Transcript.model_validate(result))
        else:
            from bgmasr import BgASR

            srt = BgASR.srt(result["words"])
        Path(args.srt).write_text(srt, encoding="utf-8")
    print(
        f"Готово: {result.get('audio_s')} s запис за {result.get('total_s')} s, "
        f"{len(result.get('turns', []))} изказвания, {result.get('speakers', '?')} говорители.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
