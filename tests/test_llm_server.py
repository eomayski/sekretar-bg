"""Тестове за смяната на модела — Unsloth е заглушка с httpx.MockTransport."""

import json

import httpx
import pytest

from sekretar import jobs, settings
from sekretar.llm import LlmError, OpenAICompatClient
from sekretar.llm.server import ModelServer, load_for


class _Unsloth:
    """Състоянието на сървъра: изтеглени модели и кой е зареден."""

    def __init__(self, loaded: str | None = None, context: int = 65536) -> None:
        self.loaded, self.context = loaded, context
        self.calls: list[tuple[str, dict]] = []
        self.load_error: str | None = None
        self.busy = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        action = request.url.path.removeprefix("/v1/")
        if action == "models":
            return httpx.Response(200, json={"data": [
                {"id": m, "quant": q, "loaded": m == self.loaded,
                 **({"context_length": self.context} if m == self.loaded else {})}
                for m, q in (("qwen", "IQ4"), ("gemma", "Q4"))
            ]})
        body = json.loads(request.content)
        self.calls.append((action, body))
        if self.busy:
            return httpx.Response(409, json={"detail": "active"})
        if action == "unload":
            self.loaded = None
        elif self.load_error:
            return httpx.Response(200, json={"error": self.load_error})
        else:
            self.loaded, self.context = body["model_path"], body["max_seq_length"]
        return httpx.Response(200, json={"status": "ok"})

    def server(self) -> ModelServer:
        return ModelServer("http://x/v1", "k", httpx.Client(transport=httpx.MockTransport(self)))


def test_сменя_модела() -> None:
    unsloth = _Unsloth(loaded="qwen")
    unsloth.server().ensure("gemma", 65536)
    assert unsloth.calls == [
        ("unload", {"model_path": "qwen"}),
        ("load", {"model_path": "gemma", "gguf_variant": "Q4", "max_seq_length": 65536}),
    ]


def test_зареденият_модел_не_се_пипа() -> None:
    unsloth = _Unsloth(loaded="qwen")
    unsloth.server().ensure("qwen", 65536)
    assert unsloth.calls == []


def test_малък_контекст_се_презарежда() -> None:
    unsloth = _Unsloth(loaded="qwen", context=8192)
    unsloth.server().ensure("qwen", 65536)
    assert [a for a, _ in unsloth.calls] == ["unload", "load"]


def test_грешка_при_зареждане_с_код_200() -> None:
    unsloth = _Unsloth()
    unsloth.load_error = "няма памет"
    with pytest.raises(LlmError, match="няма памет"):
        unsloth.server().ensure("qwen")


def test_зает_модел_не_се_прекъсва() -> None:
    unsloth = _Unsloth(loaded="qwen")
    unsloth.busy = True
    with pytest.raises(LlmError, match="зает"):
        unsloth.server().free()
    assert unsloth.loaded == "qwen"


def test_неизтеглен_модел_не_се_тегли() -> None:
    unsloth = _Unsloth(loaded="qwen")
    with pytest.raises(LlmError, match="не е изтеглен"):
        unsloth.server().ensure("друг")
    assert unsloth.calls == []


def test_освобождаване() -> None:
    unsloth = _Unsloth(loaded="qwen")
    unsloth.server().free()
    unsloth.server().free()
    assert [a for a, _ in unsloth.calls] == ["unload"]


def test_друг_сървър_се_оставя() -> None:
    def ollama(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": "gemma4"}]})

    server = ModelServer("http://x/v1", http_client=httpx.Client(transport=httpx.MockTransport(ollama)))
    server.ensure("gemma4")
    server.free()


def test_спрян_сървър() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("отказана връзка")

    server = ModelServer("http://x/v1", http_client=httpx.Client(transport=httpx.MockTransport(down)))
    server.free()
    with pytest.raises(LlmError, match="Няма връзка"):
        server.ensure("qwen")


def test_картата_се_освобождава_преди_разпознаването(monkeypatch) -> None:
    order: list[str] = []

    def stop(*args, **kwargs):
        order.append("разпознаване")
        raise RuntimeError("стига толкова")

    monkeypatch.setattr(jobs, "free_gpu", lambda *a: order.append("освобождаване"))
    monkeypatch.setattr("sekretar.transcribe.transcribe_apart", stop)
    both, only = ["освобождаване", "разпознаване"], ["разпознаване"]
    # Изборът за заседанието е пред общата настройка.
    for common, options, expected in (("cuda", None, both), ("cpu", None, only),
                                      ("cuda", {"asr_device": "cpu"}, only), ("cpu", {"asr_device": "cuda"}, both)):
        order.clear()
        monkeypatch.setenv("SEKRETAR_ASR_DEVICE", common)
        meeting = type("M", (), {"recording_path": "x.mp4", "options": options})()
        with pytest.raises(RuntimeError):
            jobs.transcribe_meeting(None, meeting)
        assert order == expected


def test_черновата_и_корекцията_зареждат_своя_модел(monkeypatch) -> None:
    loaded: list[str] = []
    monkeypatch.setattr(jobs, "load_for", lambda client: loaded.append(client.model))
    monkeypatch.setenv("SEKRETAR_PROOFREAD_MODEL", "gemma")
    jobs._load_model(OpenAICompatClient("http://x/v1", "qwen"))
    jobs._load_model(settings.load().proofread_client())
    assert loaded == ["qwen", "gemma"]


МИСЛИ = {"chat_template_kwargs": {"enable_thinking": True}}


@pytest.mark.parametrize(("capabilities", "expected"), [
    ({"reasoning": True, "reasoning_effort_levels": ["low", "high"]}, {**МИСЛИ, "reasoning_effort": "high"}),
    ({"reasoning": True, "reasoning_effort_levels": ["low"]}, МИСЛИ),
    ({"reasoning": True}, МИСЛИ),
    ({"reasoning": False}, {}),
    ({"tools": True}, МИСЛИ),
    (None, МИСЛИ),
])
def test_мисленето_се_иска_според_модела(monkeypatch, capabilities, expected) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [
            {"id": "друг", "loaded": False, "capabilities": {"reasoning": False}},
            {"id": "qwen", "loaded": True, "context_length": 65536, "capabilities": capabilities},
        ]})

    monkeypatch.setattr("sekretar.llm.server.ModelServer", lambda *a: ModelServer(
        "http://x/v1", http_client=httpx.Client(transport=httpx.MockTransport(server))))
    client = OpenAICompatClient("http://x/v1", "qwen", extra_body=МИСЛИ)
    load_for(client)
    assert client.extra_body == expected
    proofreader = OpenAICompatClient("http://x/v1", "qwen")  # не иска мислене — не се променя
    load_for(proofreader)
    assert proofreader.extra_body == {}


def test_след_смяна_на_модела_се_връща_какво_умее() -> None:
    unsloth = _Unsloth(loaded="gemma")
    assert unsloth.server().ensure("qwen") is None  # заглушката не съобщава възможности
    assert unsloth.loaded == "qwen"
