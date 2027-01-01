"""Нови версии на моделите за реч: какво се предлага и кога се приема изтегленото."""

import hashlib

import httpx
import pytest

from sekretar import asr_models, second_listener, settings

V1, V3, V3_8 = "bgmasr-tiny-v1-int4.tzf", "bgmasr-tiny-v3-int4.tzf", "bgmasr-tiny-v3-int8.tzf"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    tiny, main = tmp_path / "tiny", tmp_path / "main"
    tiny.mkdir()
    for name in (V1, second_listener.VAD, second_listener.LIBRARY):
        (tiny / name).write_bytes(b"x")
    cache = main / ".cache/huggingface/download"
    cache.mkdir(parents=True)
    (cache / "model.safetensors.metadata").write_text("комит\nстара\n1\n", encoding="utf-8")
    monkeypatch.setenv("SEKRETAR_SECOND_ASR_DIR", str(tiny))
    monkeypatch.setenv("SEKRETAR_BGMASR_DIR", str(main))
    monkeypatch.setenv("SEKRETAR_SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(second_listener, "check", lambda path: None)
    return tiny


def _hub(content: bytes = b"new", sent: bytes | None = None, main_sum: str = "стара") -> httpx.Client:
    def file(path: str, oid: str) -> dict:
        return {"type": "file", "path": path, "oid": "git", "size": len(content), "lfs": {"oid": oid}}

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/resolve/" in path:
            return httpx.Response(200, content=content if sent is None else sent)
        if "/tree/" not in path:
            return httpx.Response(200, json={"sha": "abc", "lastModified": "2027-01-01T11:03:49.000Z"})
        if "bgmasr-tiny" in path:
            oid = hashlib.sha256(content).hexdigest()
            return httpx.Response(200, json=[file(n, oid) for n in (V3_8, V1, V3)])
        return httpx.Response(200, json=[file("README.md", "нова"), file("model.safetensors", main_sum)])

    return httpx.Client(transport=httpx.MockTransport(answer))


def test_предлагат_се_неизтеглените_версии_от_най_новата(folder) -> None:
    found = asr_models.published(_hub())
    assert found.newer and [f.name for f in found.files] == [V3_8, V3] and found.main_changed == []
    (folder / V3).write_bytes(b"x")
    found = asr_models.published(_hub(main_sum="нова"))
    assert not found.newer and [f.name for f in found.files] == [V3_8] and found.main_changed == ["model.safetensors"]


def test_изтеглената_се_избира_и_старата_може_да_се_върне(folder) -> None:
    assert asr_models.installed().chosen == V1
    state = asr_models.choose(V3_8, _hub())
    assert state.chosen == V3_8 and [m.name for m in state.models] == [V3_8, V1]
    assert (folder / V3_8).read_bytes() == b"new"
    assert asr_models.choose(V1).chosen == V1  # без интернет
    settings.save(base_url="http://127.0.0.1:8888/v1", draft_model="a", proofread_model="b", proofread=False, asr_device="cpu")
    assert settings.load().second_model == V1  # „Запази“ не я сменя
    (folder / V1).unlink()
    assert asr_models.installed().chosen == V3_8  # избраният файл вече го няма


def test_изтриват_се_всички_без_избраната(folder) -> None:
    (folder / V3).write_bytes(b"x")
    (folder / V3_8).write_bytes(b"x")
    with pytest.raises(ValueError, match="сменена"):
        asr_models.remove_others(V1)  # на екрана е стара информация; важи най-новата
    assert len(second_listener.models()) == 3
    asr_models.choose(V3)
    state = asr_models.remove_others(V3)
    assert state.ready and state.chosen == V3 and second_listener.models() == [V3]


@pytest.mark.parametrize("sent, problem, message", [
    (b"half", None, "повреден"), (None, "unknown format", "библиотека")])
def test_негодният_файл_не_остава(folder, monkeypatch, sent, problem, message) -> None:
    monkeypatch.setattr(second_listener, "check", lambda path: problem)
    with pytest.raises(ValueError, match=message):
        asr_models.choose(V3_8, _hub(sent=sent))
    assert second_listener.models() == [V1] and not list(folder.glob("*.part"))
    assert settings.load().second_model is None


def test_чуждо_име_не_се_приема(folder) -> None:
    for name in ("../x.tzf", "config.json", "bgmasr-tiny-v3-int8.tzf.exe"):
        with pytest.raises(ValueError, match="Няма такава"):
            asr_models.choose(name, _hub())


def test_без_връзка(folder) -> None:
    def fail(request):
        raise httpx.ConnectError("няма")

    with pytest.raises(ValueError, match="Няма връзка"):
        asr_models.published(httpx.Client(transport=httpx.MockTransport(fail)))
