"""Тестове за гласовите отпечатъци — без модел, с фалшив ембедер."""

from pathlib import Path

import numpy as np

from sekretar.voiceprints import (
    SAMPLE_RATE,
    identify,
    library_matrix,
    load_library,
    relabel,
    save_library,
    speech_spans,
)


def _unit(*values: float) -> list[float]:
    v = np.array(values, dtype=float)
    return (v / np.linalg.norm(v)).tolist()


LIBRARY = {
    "Стефан Марчев": [{"секунди": 20.0, "отпечатък": _unit(1, 0, 0)}],
    "Жана Кисьова": [
        {"секунди": 10.0, "отпечатък": _unit(0, 1, 0)},
        {"секунди": 10.0, "отпечатък": _unit(0, 1, 0.2)},
    ],
}


class _FakeEmbedder:
    """Връща ембединг по началото на отрязъка — вместо истинския ECAPA."""

    def __init__(self, by_start: dict[float, list[float] | None]) -> None:
        self.by_start = by_start

    def embed_segments(self, audio, spans):
        v = self.by_start[spans[0][0]]
        return None if v is None else np.array(v)


def test_library_matrix_средно_и_нормирано() -> None:
    names, matrix = library_matrix(LIBRARY)
    assert names == ["Стефан Марчев", "Жана Кисьова"]
    assert np.allclose(np.linalg.norm(matrix, axis=1), 1.0)
    assert matrix[1][1] > 0.99


def test_save_and_load_library(tmp_path: Path) -> None:
    path = tmp_path / "lib" / "sak.json"
    assert load_library(path) == {}
    save_library(path, LIBRARY)
    assert load_library(path) == LIBRARY


def test_speech_spans_най_дългите_отрязъци() -> None:
    words = [
        {"spk": 1, "start": 0.0, "end": 2.0},
        {"spk": 1, "start": 2.2, "end": 5.0},   # пауза 0.2 s — същият отрязък 0–5
        {"spk": 0, "start": 5.1, "end": 6.0},
        {"spk": 1, "start": 6.5, "end": 8.0},   # 1.5 s — твърде кратко
        {"spk": 1, "start": 10.0, "end": 20.0},  # 10 s
    ]
    assert speech_spans(words, 1, max_seconds=12.0) == [(0.0, 2.0), (10.0, 20.0)]
    assert speech_spans(words, 1, max_seconds=30.0) == [(0.0, 5.0), (10.0, 20.0)]


def test_identify_сигурно_несигурно_и_кратко() -> None:
    turns = [
        {"speaker": 1, "start": 0.0, "end": 10.0},   # ясно Марчев
        {"speaker": 0, "start": 10.0, "end": 20.0},  # между двамата — несигурно
        {"speaker": 8, "start": 20.0, "end": 30.0},  # непознат глас
        {"speaker": 1, "start": 30.0, "end": 30.5},  # твърде кратко
    ]
    embedder = _FakeEmbedder(
        {0.0: _unit(1, 0.1, 0), 10.0: _unit(1, 1, 0), 20.0: _unit(0, 0, 1), 30.0: None}
    )
    results = identify(embedder, np.zeros(SAMPLE_RATE), turns, LIBRARY)
    assert [r.име for r in results] == ["Стефан Марчев", None, None, None]
    assert results[1].кандидат in ("Стефан Марчев", "Жана Кисьова") and results[1].разлика < 0.1
    assert results[2].прилика < 0.45

    out = relabel({"text": "", "turns": turns}, results)
    assert [t["speaker"] for t in out["turns"]] == ["Стефан Марчев", "SPEAKER_00", "SPEAKER_08", "SPEAKER_01"]
    # Оригиналът не е променен.
    assert turns[0]["speaker"] == 1
