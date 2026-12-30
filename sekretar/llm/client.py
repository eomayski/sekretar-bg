"""Абстракция над LLM бекендите (LLM Client abstraction).

Позволява смяна на модел/доставчик без преработка: OpenAI-съвместим
(Ollama/llama.cpp) или Anthropic API. Всички лоши отговори минават през
``complete_json`` с валидация по pydantic схема и повторни опити.
"""

from __future__ import annotations

import json
import os
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

# Черновите искат мислене изрично: изборът в Unsloth не стига до заявките при енджин
# Strata и черновата минава без мислене, без никакво предупреждение (мерено 2026-12-30).
# Това е общата форма; след зареждането ``server.load_for`` я нагажда към модела.
WITH_THINKING: dict[str, object] = {"chat_template_kwargs": {"enable_thinking": True}}

_JSON_FENCE_RE = re.compile(r"```(?:json)?[ \t]*\n?(.*?)```", re.DOTALL)

_JSON_SYSTEM_INSTRUCTION = (
    "Отговаряй САМО с валиден JSON, който съответства на следната схема, "
    "без никакъв друг текст, обяснения или формулировки:\n"
)


class LlmError(Exception):
    """Грешка при обаждане до LLM бекенд или невалиден отговор."""


Progress = Callable[[dict[str, Any]], None]


class LlmClient(ABC):
    """Абстрактен клиент за LLM — имплементирай ``chat``.

    ``on_progress`` (ако е зададен) получава докато моделът пише речник с
    ``етап`` („чете входа“/„мисли“/„пише“), ``токени``, ``мислене``,
    ``скорост`` (токени/с от първия токен) и ``опит``/``опити``.
    """

    on_progress: Progress | None = None

    def _progress(self, **fields: Any) -> None:
        if self.on_progress is not None:
            self.on_progress(fields)

    @abstractmethod
    def chat(self, system: str, user: str) -> str:
        """Връща суровия текст на асистента."""

    def complete_json(
        self,
        system: str,
        user: str,
        schema: type[T],
        max_retries: int = 2,
        context: dict[str, Any] | None = None,
    ) -> T:
        """Изважда структуриран отговор, валиден по ``schema``.

        При невалиден JSON (не се парсва или не минава валидацията) опитва
        до ``max_retries`` пъти, като изпраща грешката на модела и го моли
        за коригиран отговор. Ако всички опити са невалидни — хвърля ``LlmError``.
        ``context`` се подава на валидаторите на схемата (pydantic ``context``).
        """
        system_prompt = system + "\n\n" + _JSON_SYSTEM_INSTRUCTION
        system_prompt += json.dumps(schema.model_json_schema(), ensure_ascii=False)

        current_user = user
        last_error: ValidationError | None = None
        last_answer: str | None = None

        attempts = max_retries + 1
        for attempt in range(1, attempts + 1):
            self._progress(етап="чака модела", токени=0, мислене=0, опит=attempt, опити=attempts)
            answer = self.chat(system_prompt, current_user)
            last_answer = answer
            cleaned = _strip_json_fence(answer)
            try:
                return schema.model_validate_json(cleaned, context=context)
            except ValidationError as exc:
                last_error = exc
                current_user = (
                    f"{user}\n\n---\n"
                    f"Предишният ти отговор не е валиден по схемата:\n{answer}\n\n"
                    f"Грешка при валидация:\n{exc}\n\n"
                    "Дай коригиран отговор само като валиден JSON по схемата, без друг текст."
                )

        raise LlmError(
            f"Моделът не даде валиден отговор след {attempts} опита. "
            f"Последен отговор: {last_answer!r}\n"
            f"Последна грешка при валидация: {last_error}"
        )


def _raise_server_error(data: Any) -> None:
    """Unsloth и llama.cpp пращат грешката („Compute error.“) в тялото при код 200."""
    error = data.get("error") if isinstance(data, dict) else None
    if error:
        message = error.get("message") if isinstance(error, dict) else error
        raise LlmError(f"Сървърът за модели върна грешка: {message or error}")


def _strip_json_fence(text: str) -> str:
    """Премахва ```json ... ``` markdown обвивка, ако има такава.

    Работи и когато моделът е добавил текст преди/след оградата.
    """
    match = _JSON_FENCE_RE.search(text)
    text = (match.group(1) if match else text).strip()
    # Gemma понякога преписва схемата преди отговора: „{"$defs": …} {…}“ или „{"$defs": …, …}“.
    if re.match(r'\{\s*"\$defs"', text):
        text = re.split(r"\}\s*(?=\{)", text)[-1]
        try:
            data = json.loads(text)
        except ValueError:
            return text
        if "$defs" in data and len(data) > 1:
            del data["$defs"]
            text = json.dumps(data, ensure_ascii=False)
    return text


class OpenAICompatClient(LlmClient):
    """Клиент за OpenAI-съвместими API (Ollama, llama.cpp server, vLLM…)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 600.0,
        temperature: float | None = 0.0,
        http_client: httpx.Client | None = None,
        extra_body: dict[str, object] | None = None,
    ) -> None:
        """``extra_body`` се добавя към всяка заявка — например
        ``{"chat_template_kwargs": {"enable_thinking": False}}`` изключва мисленето."""
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.extra_body = dict(extra_body or {})
        # Натрупани токени и скорост от отговорите (за eval) — вж. ``_record``.
        self.stats: dict[str, float] = {}
        self._owns_http_client = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout)

    def chat(self, system: str, user: str) -> str:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self.temperature is not None:
            body["temperature"] = self.temperature
        body.update(self.extra_body)
        try:
            if self.on_progress is not None:
                data = self._stream(body, headers)
            else:
                response = self._http.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
                response.raise_for_status()
                data = response.json()
            _raise_server_error(data)
            self._record(data)
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise LlmError(
                    "Отговорът е отрязан от лимита за токени (finish_reason=\"length\"). "
                    "Повторение няма да помогне — увеличете максималните токени или намалете входа."
                )
            content = choice.get("message", {}).get("content")
            if not isinstance(content, str):
                raise LlmError(
                    f"OpenAI-съвместимият API върна нетекстово съдържание: {content!r}. "
                    "Това се случва при reasoning модели, когато лимитът за токени е изчерпан по време на мисленето."
                )
            return content
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LlmError(f"OpenAI-съвместимият API върна грешка: {exc}") from exc

    def _stream(self, body: dict[str, object], headers: dict[str, str]) -> dict[str, Any]:
        """Поточен отговор (за напредъка) — сглобява се във вида на обикновения."""
        body = {**body, "stream": True, "stream_options": {"include_usage": True}}
        content: list[str] = []
        reasoning: list[str] = []
        data: dict[str, Any] = {}
        finish: str | None = None
        last = 0.0
        first: float | None = None  # първият токен — скоростта е от него, без четенето на входа
        with self._http.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=headers) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line.removeprefix("data:").strip()
                if payload == "[DONE]":
                    break
                chunk = json.loads(payload)
                _raise_server_error(chunk)
                for key in ("usage", "timings"):
                    if chunk.get(key):
                        data[key] = chunk[key]
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("reasoning_content"):
                        reasoning.append(delta["reasoning_content"])
                    if delta.get("content"):
                        content.append(delta["content"])
                    finish = choice.get("finish_reason") or finish
                now = time.monotonic()
                tokens = len(content) + len(reasoning)
                if tokens and first is None:
                    first = now
                if now - last >= 1:
                    last = now
                    stage = "пише" if content else "мисли" if reasoning else "чете входа"
                    speed = round(tokens / (now - first), 1) if first is not None and now > first else None
                    self._progress(етап=stage, токени=tokens, мислене=len(reasoning), скорост=speed)
        message: dict[str, Any] = {"content": "".join(content) if content or not reasoning else None}
        if reasoning:
            message["reasoning_content"] = "".join(reasoning)
        data["choices"] = [{"message": message, "finish_reason": finish}]
        return data

    def _record(self, data: dict[str, Any]) -> None:
        """Натрупва броя токени от ``usage`` и скоростта от ``timings`` (llama.cpp)."""
        usage = data.get("usage") or {}
        timings = data.get("timings") or {}
        message = (data.get("choices") or [{}])[0].get("message") or {}
        s = self.stats
        s["входни_токени"] = s.get("входни_токени", 0) + usage.get("prompt_tokens", 0)
        s["изходни_токени"] = s.get("изходни_токени", 0) + usage.get("completion_tokens", 0)
        s["мислене_знаци"] = s.get("мислене_знаци", 0) + len(message.get("reasoning_content") or "")
        if "prompt_per_second" in timings:
            s["вход_т/с"] = round(timings["prompt_per_second"], 1)
        if "predicted_per_second" in timings:
            s["изход_т/с"] = round(timings["predicted_per_second"], 1)

    def close(self) -> None:
        if self._owns_http_client:
            self._http.close()


class AnthropicClient(LlmClient):
    """Клиент за Anthropic Messages API."""

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str = "https://api.anthropic.com",
        max_tokens: int = 16000,
        timeout: float = 600.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.max_tokens = max_tokens
        self._owns_http_client = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout)

    def chat(self, system: str, user: str) -> str:
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "max_tokens": self.max_tokens,
        }
        try:
            response = self._http.post(f"{self.base_url}/v1/messages", json=body, headers=headers)
            response.raise_for_status()
            data = response.json()
            if data.get("stop_reason") == "max_tokens":
                raise LlmError(
                    "Отговорът е отрязан от лимита за токени (stop_reason=\"max_tokens\"). "
                    "Повторение няма да помогне — увеличете max_tokens или намалете входа."
                )
            return "".join(
                block.get("text", "")
                for block in data.get("content", [])
                if block.get("type") == "text"
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LlmError(f"Anthropic API върна грешка: {exc}") from exc

    def close(self) -> None:
        if self._owns_http_client:
            self._http.close()


def client_from_env() -> LlmClient:
    """Създава клиент според ``SEKRETAR_LLM_BACKEND`` (openai или anthropic)."""
    backend = os.environ.get("SEKRETAR_LLM_BACKEND", "openai").lower()

    if backend == "openai":
        return OpenAICompatClient(
            base_url=os.environ.get("SEKRETAR_LLM_BASE_URL", "http://127.0.0.1:8888/v1"),
            model=os.environ.get("SEKRETAR_LLM_MODEL", "unsloth/Qwen4-35B-A3B-GGUF"),
            api_key=os.environ.get("SEKRETAR_LLM_API_KEY"),
            # С мислене локалният модел пише ~30 000 токена за чернова (~20 мин).
            timeout=float(os.environ.get("SEKRETAR_LLM_TIMEOUT", "3600")),
            extra_body=WITH_THINKING,
        )

    if backend == "anthropic":
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise LlmError("SEKRETAR_LLM_BACKEND=anthropic изисква ANTHROPIC_API_KEY да е зададен.")
        return AnthropicClient(
            model=os.environ.get("SEKRETAR_LLM_MODEL", "claude-sonnet-5-5"),
            api_key=api_key,
        )

    raise LlmError(f"Неизвестен LLM бекенд: {backend!r} (очаквано 'openai' или 'anthropic').")