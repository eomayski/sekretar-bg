"""Тестове за работника."""

from pathlib import Path

from sekretar.worker import single_instance


def test_втори_работник_не_тръгва(tmp_path: Path) -> None:
    lock = tmp_path / "worker.lock"
    first = single_instance(lock)
    assert first is not None
    assert single_instance(lock) is None
    first.close()
    again = single_instance(lock)
    assert again is not None
    again.close()
