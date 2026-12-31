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
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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


class _ServiceError(LlmError):
    """Отказ на външната услуга; ``wait`` — след колко секунди самата тя иска нов опит."""

    def __init__(self, status: int, message: str, wait: float = 0.0) -> None:
        super().__init__(message)
        self.status, self.wait = status, wait


_REFUSED = {
    401: "Външната услуга отказа достъп — проверете ключа в „Настройки“.",
    403: "Външната услуга отказа достъп — проверете ключа и правата му.",
    404: "Външната услуга не намира модела — проверете името и адреса в „Настройки“.",
    429: "Лимитът на външната услуга е изчерпан — изчакайте или проверете плана си.",
}
# При претоварване или лимит за минута: нов опит след толкова секунди.
_WAITS = (5.0, 15.0, 30.0, 60.0)


def _text_of(content: Any) -> str:
    """Текстът от отговора; Mistral го дава на части, като отделя мисленето."""
    if isinstance(content, list):
        return "".join(p.get("text") or "" for p in content if isinstance(p, dict) and p.get("type") == "text")
    return content or ""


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
        external: bool = False,
    ) -> None:
        """``extra_body`` се добавя към всяка заявка — например
        ``{"chat_template_kwargs": {"enable_thinking": False}}`` изключва мисленето.

        ``external`` — платена услуга извън компютъра (Gemini, OpenAI): изчаква при лимит,
        обяснява отказите и не разчита на полетата, които знаят само локалните сървъри."""
        self.external = external
        self.effort: str | None = "high" if external else None  # колко да мисли външният модел
        self._refused: set[str] = set()  # незадължителни полета, които услугата не приема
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
        if self.effort:  # OpenRouter описва степента в отделен обект
            key, value = ("reasoning", {"effort": self.effort}) if "openrouter.ai" in self.base_url else (
                "reasoning_effort", self.effort)
            body[key] = value
        try:
            data = self._ask_external(body, headers) if self.external else self._ask(body, headers)
            _raise_server_error(data)
            self._record(data)
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise LlmError(
                    "Отговорът е отрязан от лимита за токени (finish_reason=\"length\"). "
                    "Повторение няма да помогне — увеличете максималните токени или намалете входа."
                )
            if self.external and choice.get("finish_reason") == "content_filter":
                raise LlmError("Външната услуга отказа да обработи текста (филтър за съдържание). Ползвайте локалния модел.")
            content = choice.get("message", {}).get("content")
            if isinstance(content, list):
                content = _text_of(content)
            if not isinstance(content, str):
                raise LlmError(
                    f"OpenAI-съвместимият API върна нетекстово съдържание: {content!r}. "
                    "Това се случва при reasoning модели, когато лимитът за токени е изчерпан по време на мисленето."
                )
            return content
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LlmError(f"OpenAI-съвместимият API върна грешка: {exc}") from exc

    def _ask(self, body: dict[str, object], headers: dict[str, str]) -> dict[str, Any]:
        if self.on_progress is not None:
            return self._stream(body, headers)
        response = self._http.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
        self._check(response)
        return response.json()

    def _ask_external(self, body: dict[str, object], headers: dict[str, str]) -> dict[str, Any]:
        waits = list(_WAITS)
        while True:
            for name in self._refused:
                body.pop(name, None)
            try:
                return self._ask(body, headers)
            except _ServiceError as exc:
                # Не всеки модел приема степен на мислене, а не всяка услуга — отчета за токените.
                extra = next((n for n in ("reasoning", "reasoning_effort", "stream_options")
                              if n not in self._refused and (n in body or n == "stream_options" and self.on_progress)), None)
                if exc.status in (400, 422) and extra:
                    self._refused.add(extra)
                    continue
                if exc.status not in (429, 500, 502, 503, 504, 529) or not waits:
                    raise
                pause = min(max(waits.pop(0), exc.wait), 120.0)
            except httpx.ConnectError as exc:
                if not waits:
                    raise LlmError("Няма връзка с външната услуга — проверете интернета и адреса в „Настройки“.") from exc
                pause = waits.pop(0)
            self._progress(етап="изчаква външната услуга")
            time.sleep(pause)

    def _check(self, response: httpx.Response) -> None:
        if not self.external or response.is_success:
            response.raise_for_status()
            return
        response.read()
        try:
            data = response.json()
            error = (data[0] if isinstance(data, list) else data)["error"]
            detail = str(error.get("message") if isinstance(error, dict) else error)
        except (ValueError, KeyError, IndexError, TypeError):
            detail = response.text
        if self.api_key:
            detail = detail.replace(self.api_key, "…")
        try:
            wait = float(response.headers.get("retry-after", 0))
        except ValueError:
            wait = 0.0
        message = _REFUSED.get(response.status_code, f"Външната услуга върна грешка {response.status_code}.")
        raise _ServiceError(response.status_code, f"{message} ({detail.strip()[:300]})", wait)

    def _stream(self, body: dict[str, object], headers: dict[str, str]) -> dict[str, Any]:
        """Поточен отговор (за напредъка) — сглобява се във вида на обикновения."""
        body = {**body, "stream": True}
        if "stream_options" not in self._refused:
            body["stream_options"] = {"include_usage": True}
        content: list[str] = []
        reasoning: list[str] = []
        data: dict[str, Any] = {}
        finish: str | None = None
        last = 0.0
        first: float | None = None  # първият токен — скоростта е от него, без четенето на входа
        with self._http.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=headers) as response:
            self._check(response)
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
                    if thought := delta.get("reasoning_content") or delta.get("reasoning"):
                        reasoning.append(str(thought))
                    if text := _text_of(delta.get("content")):
                        content.append(text)
                    finish = choice.get("finish_reason") or finish
                now = time.monotonic()
                tokens = len(content) + len(reasoning)
                if self.external and tokens:  # пристига на големи парчета, а не по токен
                    tokens = max(1, sum(map(len, content)) // 3)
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


# При отказ от защитните филтри на тези модели услугата сама пробва друг свой модел.
_WITH_FALLBACK = ("claude-fable-5", "claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6")


class AnthropicClient(LlmClient):
    """Claude през официалния пакет ``anthropic`` — той сам повтаря при претоварване."""

    external = True

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str = "https://api.anthropic.com",
        max_tokens: int = 64_000,
        timeout: float = 900.0,
        http_client: Any = None,
    ) -> None:
        """``http_client`` е за тестовете (``anthropic.DefaultHttpxClient``)."""
        try:
            import anthropic
        except ImportError as exc:
            raise LlmError("Липсва пакетът „anthropic“ — изпълнете отново инсталацията от README.") from exc
        self._sdk = anthropic
        self.model = model
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.effort: str | None = "high"
        self._plain = False  # по-стар модел, който не приема степен на мислене
        self._client = anthropic.Anthropic(
            api_key=api_key, base_url=base_url, timeout=timeout, max_retries=4, http_client=http_client)

    def models(self) -> list[dict[str, Any]]:
        with self._explained():
            return [{"id": m.id} for m in self._client.models.list()]

    def chat(self, system: str, user: str) -> str:
        with self._explained():
            try:
                message = self._ask(system, user)
            except self._sdk.BadRequestError:
                if self._plain or not self.effort:
                    raise
                self._plain = True
                message = self._ask(system, user)
        if message.stop_reason == "max_tokens":
            raise LlmError(
                "Отговорът е отрязан от лимита за токени (stop_reason=\"max_tokens\"). "
                "Повторение няма да помогне — увеличете max_tokens или намалете входа."
            )
        if message.stop_reason == "refusal":
            raise LlmError("Claude отказа да обработи текста (филтър за съдържание). Ползвайте локалния модел.")
        return "".join(block.text for block in message.content if block.type == "text")

    def _ask(self, system: str, user: str) -> Any:
        options: dict[str, Any] = {}
        if self.effort and not self._plain:
            options = {"thinking": {"type": "adaptive"}, "output_config": {"effort": self.effort}}
        if self.model.startswith(_WITH_FALLBACK):
            options |= {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        started, last, size, stage = time.monotonic(), 0.0, 0, "чете входа"
        with self._client.beta.messages.stream(
            model=self.model, max_tokens=self.max_tokens, system=system,
            messages=[{"role": "user", "content": user}], **options,
        ) as stream:
            for event in stream:
                if event.type == "content_block_start":
                    stage = {"thinking": "мисли", "text": "пише"}.get(event.content_block.type, stage)
                elif event.type == "text":
                    size += len(event.text)
                now = time.monotonic()
                if now - last >= 1:
                    last = now
                    tokens = size // 3  # приблизително; точният брой идва накрая
                    self._progress(етап=stage, токени=tokens, скорост=round(tokens / (now - started), 1) if tokens else None)
            message = stream.get_final_message()
        self._progress(токени=message.usage.output_tokens)
        return message

    @contextmanager
    def _explained(self) -> Iterator[None]:
        sdk = self._sdk

        def error(text: str, exc: Exception) -> LlmError:
            return LlmError(f"{text} ({str(exc).replace(self.api_key, '…')[:300]})")

        try:
            yield
        except (sdk.AuthenticationError, sdk.PermissionDeniedError) as exc:
            raise error(_REFUSED[401], exc) from exc
        except sdk.NotFoundError as exc:
            raise error(_REFUSED[404], exc) from exc
        except sdk.RateLimitError as exc:
            raise error(_REFUSED[429], exc) from exc
        except sdk.APIStatusError as exc:
            raise error(f"Външната услуга върна грешка {exc.status_code}.", exc) from exc
        except sdk.APIConnectionError as exc:
            raise error("Няма връзка с външната услуга — проверете интернета.", exc) from exc
        except sdk.AnthropicError as exc:
            raise error("Външната услуга не отговори както се очаква.", exc) from exc

    def close(self) -> None:
        self._client.close()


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