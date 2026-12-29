"""Тестовете не четат и не променят настройките на истинското приложение."""

import os

import pytest


@pytest.fixture(autouse=True)
def _own_settings(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("SEKRETAR_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("SEKRETAR_SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("SEKRETAR_BACKUP_DIR", str(tmp_path / "backup"))
