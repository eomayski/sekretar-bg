"""Тестове за LlmClient — без мрежа, чрез httpx.MockTransport."""

import json

import httpx
import pytest

from sekretar.llm.client import (
    AnthropicClient,
    LlmClient,
    LlmError,
    OpenAICompatClient,
    client_from_env,
)
from sekretar.schema import Протокол


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _openai_response(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


class _StubClient(LlmClient):
    """Клиент със фиксиран списък от отговори."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str]] = []

    def chat(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.answers.pop(0)


def _валиден_json() -> str:
    return Протокол(
        орган="Общински съвет",
        дата="2026-12-15",
        присъстващи=["Иван Петров"],
        отсъстващи=[],
        точки=[],
    ).model_dump_json()


def test_openai_клиент_праща_правилен_url_и_body() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return _openai_response("здравей")

    client = OpenAICompatClient(
        base_url="http://localhost:8888/v1",
        model="test-model",
        api_key="secret",
        http_client=_mock_client(handler),
    )
    result = client.chat("system prompt", "user prompt")

    assert result == "здравей"
    assert captured["url"] == "http://localhost:8888/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer secret"
    assert captured["body"]["model"] == "test-model"
    assert captured["body"]["temperature"] == 0.0
    assert captured["body"]["messages"] == [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "user prompt"},
    ]


def test_openai_клиент_temperature_none_без_ключ() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return _openai_response("ok")

    client = OpenAICompatClient(
        base_url="http://localhost:8888/v1",
        model="test-model",
        temperature=None,
        http_client=_mock_client(handler),
    )
    client.chat("s", "u")
    assert "temperature" not in captured["body"]


def test_openai_клиент_без_api_key_без_authorization() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = dict(request.headers)
        return _openai_response("ok")

    client = OpenAICompatClient(
        base_url="http://localhost:8888/v1",
        model="test-model",
        http_client=_mock_client(handler),
    )
    client.chat("s", "u")
    assert "authorization" not in captured["headers"]


def test_openai_null_content_хвърля_llmerror() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"role": "assistant", "content": None},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    client = OpenAICompatClient(
        base_url="http://localhost:8888/v1",
        model="test-model",
        http_client=_mock_client(handler),
    )
    with pytest.raises(LlmError):
        client.chat("s", "u")


def test_openai_finish_reason_length_хвърля_llmerror() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": "част отговор"}, "finish_reason": "length"}
                ]
            },
        )

    client = OpenAICompatClient(
        base_url="http://localhost:8888/v1",
        model="test-model",
        http_client=_mock_client(handler),
    )
    with pytest.raises(LlmError) as excinfo:
        client.chat("s", "u")
    assert "токени" in str(excinfo.value)


def test_anthropic_max_tokens_хвърля_llmerror() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "част отговор"}],
                "stop_reason": "max_tokens",
            },
        )

    client = AnthropicClient(
        model="claude-test",
        api_key="sk-test",
        http_client=_mock_client(handler),
    )
    with pytest.raises(LlmError) as excinfo:
        client.chat("s", "u")
    assert "токени" in str(excinfo.value)


def test_openai_http_грешка_хвърля_llmerror() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    client = OpenAICompatClient(
        base_url="http://localhost:8888/v1",
        model="test-model",
        http_client=_mock_client(handler),
    )
    with pytest.raises(LlmError):
        client.chat("s", "u")


def test_anthropic_клиент_хедъри_и_пропуска_thinking() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "content": [
                    {"type": "thinking", "thinking": "скрито мислене"},
                    {"type": "text", "text": "част 1"},
                    {"type": "text", "text": "част 2"},
                ]
            },
        )

    client = AnthropicClient(
        model="claude-test",
        api_key="sk-test",
        http_client=_mock_client(handler),
    )
    result = client.chat("s", "u")

    assert result == "част 1част 2"
    assert captured["url"] == "https://api.anthropic.com/v1/messages"
    assert captured["headers"]["x-api-key"] == "sk-test"
    assert captured["headers"]["anthropic-version"] == "2023-06-01"
    assert captured["body"]["system"] == "s"
    assert captured["body"]["messages"] == [{"role": "user", "content": "u"}]
    assert captured["body"]["max_tokens"] == 16000


def test_complete_json_махва_markdown_ограда() -> None:
    stub = _StubClient([f"Ето JSON:\n```json\n{_валиден_json()}\n```"])
    result = stub.complete_json("sys", "user", Протокол)
    assert result.орган == "Общински съвет"
    assert stub.calls[0][0].startswith("sys")


def test_complete_json_схемата_е_в_системния_промпт() -> None:
    stub = _StubClient([_валиден_json()])
    stub.complete_json("моя система", "потребител", Протокол)
    system_prompt = stub.calls[0][0]
    assert system_prompt.startswith("моя система")
    assert json.dumps(Протокол.model_json_schema(), ensure_ascii=False) in system_prompt


def test_complete_json_повтаря_след_невалиден_отговор() -> None:
    stub = _StubClient(["не е JSON", _валиден_json()])
    result = stub.complete_json("sys", "user", Протокол)
    assert result.орган == "Общински съвет"
    assert len(stub.calls) == 2
    retry_user = stub.calls[1][1]
    assert "не е JSON" in retry_user
    assert "коригиран" in retry_user or "валиден" in retry_user


def test_complete_json_хвърля_след_изчерпване_на_опитите() -> None:
    stub = _StubClient(["гяв", "гяв", "гяв"])
    with pytest.raises(LlmError) as excinfo:
        stub.complete_json("sys", "user", Протокол, max_retries=2)
    assert len(stub.calls) == 3
    assert "гяв" in str(excinfo.value)


def test_client_from_env_openai_по_подразбиране(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("SEKRETAR_LLM_BACKEND", "SEKRETAR_LLM_BASE_URL", "SEKRETAR_LLM_MODEL", "SEKRETAR_LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    client = client_from_env()
    assert isinstance(client, OpenAICompatClient)
    assert client.base_url == "http://127.0.0.1:8888/v1"
    assert client.model == "unsloth/Qwen4-35B-A3B-GGUF"
    assert client.api_key is None


def test_client_from_env_anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEKRETAR_LLM_BACKEND", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("SEKRETAR_LLM_MODEL", raising=False)
    client = client_from_env()
    assert isinstance(client, AnthropicClient)
    assert client.model == "claude-sonnet-5-5"
    assert client.api_key == "sk-test"


def test_client_from_env_anthropic_без_ключ(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEKRETAR_LLM_BACKEND", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LlmError):
        client_from_env()


def test_client_from_env_неизвестен_бекенд(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEKRETAR_LLM_BACKEND", "gpt-это-не-бекенд")
    with pytest.raises(LlmError):
        client_from_env()


def test_client_from_env_openai_с_зададени_стойности(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEKRETAR_LLM_BACKEND", "openai")
    monkeypatch.setenv("SEKRETAR_LLM_BASE_URL", "http://gpu:9999/v1")
    monkeypatch.setenv("SEKRETAR_LLM_MODEL", "gguf-model")
    monkeypatch.setenv("SEKRETAR_LLM_API_KEY", "key123")
    client = client_from_env()
    assert isinstance(client, OpenAICompatClient)
    assert client.base_url == "http://gpu:9999/v1"
    assert client.model == "gguf-model"
    assert client.api_key == "key123"

def test_openai_клиент_extra_body() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return _openai_response("ok")

    client = OpenAICompatClient(
        base_url="http://localhost:8888/v1",
        model="test-model",
        http_client=_mock_client(handler),
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )
    client.chat("s", "u")
    assert captured["body"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert captured["body"]["model"] == "test-model"


def test_openai_клиент_натрупва_токени_и_скорост() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "{}", "reasoning_content": "мисля"}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
            "timings": {"prompt_per_second": 151.23, "predicted_per_second": 19.87},
        })

    client = OpenAICompatClient(base_url="http://x/v1", model="m", http_client=_mock_client(handler))
    client.chat("с", "п")
    client.chat("с", "п")
    assert client.stats == {"входни_токени": 2000, "изходни_токени": 400, "мислене_знаци": 10,
                            "вход_т/с": 151.2, "изход_т/с": 19.9}


def test_openai_поточен_отговор_с_напредък(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks = [{"choices": [{"delta": {"role": "assistant"}}]}] + [
        {"choices": [{"delta": {"reasoning_content": "мисля"}}]}] * 3 + [
        {"choices": [{"delta": {"content": "Здра"}}]},
        {"choices": [{"delta": {"content": "вей"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
    ]
    sent = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        body = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    # Всеки откъс е „след секунда“ — напредъкът се съобщава при всеки.
    clock = iter(range(1, 100))
    monkeypatch.setattr("sekretar.llm.client.time.monotonic", lambda: float(next(clock)))
    client = OpenAICompatClient("http://x/v1", "m", http_client=_mock_client(handler))
    progress: list[dict] = []
    client.on_progress = progress.append

    assert client.chat("s", "u") == "Здравей"
    assert sent["stream"] is True
    assert progress[0] == {"етап": "чете входа", "токени": 0, "мислене": 0, "скорост": None}
    assert progress[1] == {"етап": "мисли", "токени": 1, "мислене": 1, "скорост": None}
    assert progress[-1] == {"етап": "пише", "токени": 5, "мислене": 3, "скорост": 1.0}
    assert client.stats["изходни_токени"] == 5 and client.stats["мислене_знаци"] == len("мисля") * 3


@pytest.mark.parametrize("stream", [True, False])
def test_openai_грешка_в_тялото_при_код_200(stream: bool) -> None:
    error = json.dumps({"error": {"message": "Compute error.", "type": "server_error"}})

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=f"data: {error}\n\ndata: [DONE]\n\n" if stream else error)

    client = OpenAICompatClient("http://x/v1", "m", http_client=_mock_client(handler))
    client.on_progress = (lambda _: None) if stream else None
    with pytest.raises(LlmError, match="Compute error"):
        client.chat("s", "u")


@pytest.mark.parametrize("indent", [None, 2])
def test_complete_json_пропуска_преписаната_схема(indent: int | None) -> None:
    schema = json.dumps(Протокол.model_json_schema(), ensure_ascii=False, indent=indent)
    merged = json.dumps({"$defs": Протокол.model_json_schema()["$defs"], **json.loads(_валиден_json())}, indent=indent)
    for answer in (f"{schema} {_валиден_json()}", merged):
        client = _StubClient([f"```json\n{answer}\n```"])
        assert client.complete_json("s", "u", Протокол, max_retries=0) == Протокол.model_validate_json(_валиден_json())


def test_complete_json_съобщава_опита() -> None:
    client = _StubClient(["не е json", _валиден_json()])
    progress: list[dict] = []
    client.on_progress = progress.append
    client.complete_json("s", "u", Протокол)
    assert [(p["опит"], p["опити"]) for p in progress] == [(1, 3), (2, 3)]
