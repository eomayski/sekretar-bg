"""Смяна на заредения модел в Unsloth Studio.

На 8 GB видеокарта има място само за един модел: LLM-ът за черновата, този за
корекцията или bgmasr. Работникът зарежда нужния преди всяка стъпка и освобождава
картата преди разпознаването на речта.

Други сървъри (Ollama, llama.cpp) нямат тези заявки — разпознават се по липсата на
поле ``loaded`` в ``/models`` и се оставят както са.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from sekretar.llm.client import WITH_THINKING, LlmError, OpenAICompatClient

# Черновата на части е сметната за този контекст (CLAUDE.md).
CONTEXT_DEFAULT = 65_536


class ModelServer:
    """Зареденият модел зад OpenAI-съвместимия адрес ``base_url`` (…/v1)."""

    def __init__(
        self, base_url: str, api_key: str | None = None, http_client: httpx.Client | None = None
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        # Зареждането чете ~20–30 GB от диска; отговорът идва чак накрая.
        self._http = http_client or httpx.Client(timeout=httpx.Timeout(900.0, connect=10.0))
        self._http.headers.update(headers)

    def list(self) -> list[dict[str, Any]]:
        """Моделите на сървъра (в Unsloth — изтеглените)."""
        try:
            response = self._http.get(f"{self.base_url}/models")
            response.raise_for_status()
            return response.json()["data"]
        except httpx.ConnectError:
            raise
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise LlmError("Сървърът за модели отказа достъп — проверете ключа.") from exc
            raise LlmError(f"Сървърът за модели върна {exc.response.status_code}.") from exc
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LlmError(f"Сървърът за модели не отговаря както се очаква: {exc}") from exc

    def _models(self) -> list[dict[str, Any]] | None:
        """Изтеглените модели; None, ако сървърът не управлява зареждането."""
        models = self.list()
        return models if any("loaded" in m for m in models) else None

    def _post(self, action: str, body: dict[str, Any]) -> str:
        """Връща отговора като текст: при бавна заявка Unsloth дава 200 и при грешка."""
        try:
            response = self._http.post(f"{self.base_url}/{action}", json=body)
        except httpx.HTTPError as exc:
            raise LlmError(f"Заявката „{action}“ към сървъра за модели не успя: {exc}") from exc
        if response.status_code == 409:
            raise LlmError(
                "Моделът в Unsloth е зает с друг разговор и не може да се смени. "
                "Изчакайте го да свърши и повторете задачата."
            )
        text = response.text.strip()[:500]
        if response.is_error:
            raise LlmError(f"Сървърът за модели върна {response.status_code} на „{action}“: {text}")
        return text

    def ensure(self, model: str, context: int = CONTEXT_DEFAULT) -> dict[str, Any] | None:
        """Зарежда ``model`` с поне ``context`` токена, ако вече не е зареден така.

        Връща какво умее моделът (``capabilities``); None, ако сървърът не казва."""
        try:
            models = self._models()
        except httpx.ConnectError as exc:
            raise LlmError(f"Няма връзка със сървъра за модели на {self.base_url} — пуснат ли е?") from exc
        if models is None:
            return None
        if _is_ready(models, model, context):
            return _capabilities(models, model)
        entry = next((m for m in models if m["id"] == model), None)
        if entry is None:  # /load би започнал да тегли десетки GB
            raise LlmError(f"Моделът {model} не е изтеглен в Unsloth.")
        self._unload(models)
        answer = self._post("load", {
            "model_path": model, "gguf_variant": entry.get("quant"), "max_seq_length": context,
        })
        models = self._models() or []
        if not _is_ready(models, model, context):
            raise LlmError(f"Моделът {model} не се зареди с контекст {context}: {answer}")
        return _capabilities(models, model)

    def free(self) -> None:
        """Освобождава видеокартата. Спрян сървър не я заема — не е грешка."""
        try:
            models = self._models()
        except httpx.ConnectError:
            return
        if models is not None:
            self._unload(models)

    def _unload(self, models: list[dict[str, Any]]) -> None:
        loaded = [m["id"] for m in models if m.get("loaded")]
        if not loaded:
            return
        answers = [self._post("unload", {"model_path": model}) for model in loaded]
        if any(m.get("loaded") for m in self._models() or []):
            raise LlmError(f"Моделът {', '.join(loaded)} не се освободи: {' '.join(answers)}")

    def close(self) -> None:
        self._http.close()


def _is_ready(models: list[dict[str, Any]], model: str, context: int) -> bool:
    return any(
        m["id"] == model and m.get("loaded") and (m.get("context_length") or 0) >= context for m in models
    )


def _capabilities(models: list[dict[str, Any]], model: str) -> dict[str, Any] | None:
    return next((m.get("capabilities") for m in models if m["id"] == model), None)


def thinking_for(capabilities: dict[str, Any] | None) -> dict[str, object]:
    """Как да се поиска мислене от модела: нищо, ако не мисли; степен — само ако я поддържа.

    Когато сървърът не казва какво умее моделът, остава общата форма — шаблон, който не
    познава ``enable_thinking``, я пренебрегва, а непозната степен може да се откаже."""
    if not capabilities or "reasoning" not in capabilities:
        return dict(WITH_THINKING)
    if not capabilities["reasoning"]:
        return {}
    levels = capabilities.get("reasoning_effort_levels") or []
    return {**WITH_THINKING, **({"reasoning_effort": "high"} if "high" in levels else {})}


def load_for(client: OpenAICompatClient) -> None:
    """Зарежда модела на клиента (контекст — ``SEKRETAR_LLM_CONTEXT``).

    Ако клиентът иска мислене, заявката му се нагажда към това, което моделът поддържа."""
    server = ModelServer(client.base_url, client.api_key)
    try:
        capabilities = server.ensure(client.model, int(os.environ.get("SEKRETAR_LLM_CONTEXT", CONTEXT_DEFAULT)))
        if client.extra_body == WITH_THINKING:
            client.extra_body = thinking_for(capabilities)
    finally:
        server.close()


def free_gpu(base_url: str, api_key: str | None = None) -> None:
    """Освобождава видеокартата от локалния LLM (преди разпознаването на речта)."""
    server = ModelServer(base_url, api_key)
    try:
        server.free()
    finally:
        server.close()
