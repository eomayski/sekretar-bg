"""Общите настройки на обработката — от страницата „Настройки“.

Кое важи: изборът за заседанието (``Meeting.options``) → файлът с настройки →
променливите ``SEKRETAR_*`` → стойностите по подразбиране. Работникът чете файла
преди всяка задача, така че промяната важи без рестарт.

Настройките са във файл в ``data/``, а не в базата, за да не попада ключът в нейните
копия. Ключът важи само за адреса, за който е въведен: иначе някой с достъп до
приложението може да смени адреса със свой сървър и да го получи.

Външните услуги (:data:`SERVICES`) се въвеждат тук, всяка със свой ключ и модел, но не се
ползват от само себе си: към тях отива текстът на заседанието, затова се избира изрично за
всяко заседание (``Meeting.options``: ``external_draft``, ``external_check``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal, get_args
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError

from sekretar.llm import WITH_THINKING, AnthropicClient, LlmClient, LlmError, OpenAICompatClient, client_from_env
from sekretar.llm.server import ModelServer
from sekretar.second_listener import available, model_dir

BASE_URL_DEFAULT = "http://127.0.0.1:8888/v1"
DRAFT_MODEL_DEFAULT = "unsloth/Qwen4-35B-A3B-GGUF"
PROOFREAD_MODEL_DEFAULT = "unsloth/gemma-4-26B-A4B-it-GGUF"

AsrDevice = Literal["auto", "cuda", "cpu"]

# Не влизат в резервните копия и не се връщат от API-то.
KEYS = {"api_key": True, "external": {"__all__": {"key"}}}


class Service(BaseModel):
    """Външна услуга. ``url`` е празен само за „друга“ — адресът ѝ се въвежда."""

    name: str
    url: str | None = None
    note: str | None = None


SERVICES: dict[str, Service] = {
    "gemini": Service(name="Google Gemini", url="https://generativelanguage.googleapis.com/v1beta/openai",
                      note="При безплатен достъп изпратеното се използва от Google и може да се чете от хора. "
                           "За лични данни ползвайте ключ от проект с включено плащане."),
    "openai": Service(name="OpenAI", url="https://api.openai.com/v1"),
    "claude": Service(name="Anthropic Claude", url="https://api.anthropic.com"),
    "mistral": Service(name="Mistral", url="https://api.mistral.ai/v1"),
    "openrouter": Service(name="OpenRouter", url="https://openrouter.ai/api/v1",
                          note="Посредник: текстът минава през OpenRouter и отива към доставчика на избрания модел."),
    "other": Service(name="Друга услуга във формата на OpenAI"),
}


class External(BaseModel):
    """Запазеното за една външна услуга. Ключът важи само за нея (и за адреса ѝ)."""

    url: str | None = None
    key: str | None = None
    model: str | None = None


class Stored(BaseModel):
    """Съдържанието на файла; None — важи променливата от средата."""

    base_url: str | None = None
    api_key: str | None = None
    draft_model: str | None = None
    proofread_model: str | None = None
    proofread: bool | None = None
    asr_device: AsrDevice | None = None
    # Втори модел за реч проверява чутото (second_listener).
    second_listener: bool | None = None
    # Файлът на избраната версия; None — най-новата изтеглена (asr_models).
    second_model: str | None = None
    # Втора папка за резервните копия (външен диск).
    backup_dir: str | None = None
    # Избраната външна услуга и запазеното за всяка.
    external_service: str | None = None
    external: dict[str, External] = {}


class Settings(BaseModel):
    """Действащите настройки."""

    base_url: str
    api_key: str | None
    key_source: Literal["настройки", "среда"] | None
    draft_model: str
    proofread_model: str
    proofread: bool
    asr_device: AsrDevice
    backend: str
    second_listener: bool = False
    second_model: str | None = None
    backup_dir: str | None = None
    external_service: str | None = None
    external: dict[str, External] = {}

    @property
    def _chosen(self) -> External:
        return self.external.get(self.external_service or "", External())

    @property
    def external_name(self) -> str | None:
        return SERVICES[self.external_service].name if self.external_service in SERVICES else None

    @property
    def external_url(self) -> str | None:
        service = SERVICES.get(self.external_service or "")
        return service and (service.url or self._chosen.url)

    @property
    def external_key(self) -> str | None:
        return self._chosen.key

    @property
    def external_model(self) -> str | None:
        return self._chosen.model

    @property
    def external_services(self) -> list[dict[str, object]]:
        """Всички услуги за страницата с настройки — без ключовете."""
        return [{"id": id, "name": s.name, "note": s.note, "url": s.url or saved.url, "fixed": bool(s.url),
                 "key_set": bool(saved.key), "model": saved.model}
                for id, s in SERVICES.items() for saved in [self.external.get(id, External())]]

    @property
    def external_ready(self) -> bool:
        return bool(self.external_url and self.external_key and self.external_model)

    def external_client(self) -> LlmClient:
        if not self.external_ready:
            raise ValueError("Външният модел не е настроен — изберете услуга, ключ и модел в „Настройки“.")
        if self.external_service == "claude":
            return AnthropicClient(self.external_model, self.external_key, base_url=self.external_url)
        # Без температура: по-новите модели на услугите искат своята.
        return OpenAICompatClient(base_url=self.external_url, model=self.external_model, api_key=self.external_key,
                                  timeout=900.0, temperature=None, external=True)

    def external_models(self) -> list[dict[str, object]]:
        """Моделите на избраната услуга; текст от заседанията не се изпраща."""
        if not (self.external_url and self.external_key):
            raise ValueError("Въведете и запазете ключ за външната услуга.")
        if self.external_service == "claude":
            client = AnthropicClient("", self.external_key, base_url=self.external_url, timeout=15.0)
            try:
                return client.models()
            finally:
                client.close()
        server = ModelServer(self.external_url, self.external_key, httpx.Client(timeout=15.0))
        try:
            # Gemini може да върне имената като „models/…“, а в заявките се пишат без това.
            return [{"id": m["id"].removeprefix("models/")} for m in server.list()]
        except httpx.TransportError as exc:
            raise LlmError(f"Няма връзка с {self.external_url} — проверете интернета и адреса.") from exc
        finally:
            server.close()

    def draft_client(self) -> LlmClient:
        if self.backend != "openai":  # API модел за разработка — настройва се само от средата
            return client_from_env()
        return self._client(self.draft_model, extra_body=WITH_THINKING)

    def proofread_client(self) -> LlmClient:
        return self._client(self.proofread_model, temperature=None)

    def _client(self, model: str, **kwargs) -> LlmClient:
        # С мислене локалният модел пише ~30 000 токена за чернова (~20 мин).
        timeout = float(os.environ.get("SEKRETAR_LLM_TIMEOUT", "3600"))
        return OpenAICompatClient(base_url=self.base_url, model=model, api_key=self.api_key,
                                  timeout=timeout, **kwargs)


def _path() -> Path:
    return Path(os.environ.get("SEKRETAR_SETTINGS_FILE", "data/settings.json"))


def _read() -> Stored:
    path = _path()
    if not path.exists():
        return Stored()
    try:
        return Stored.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, ValueError):
        # Без подробностите от pydantic — в тях може да е ключът.
        raise ValueError(f"Файлът с настройки {path} е повреден. Поправете го или го изтрийте.") from None


def _write(stored: Stored) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    # Само за собственика (под Windows важат правата на папката).
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
        json.dump(stored.model_dump(exclude_none=True), out, ensure_ascii=False, indent=2)
    os.replace(temporary, path)


def normalize_url(url: str) -> str:
    """Адресът без наклонена черта накрая; ValueError, ако не е http(s) адрес."""
    url = url.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Адресът трябва да е от вида http://127.0.0.1:8888/v1.")
    return url


def _external_url(url: str) -> str:
    try:
        url = normalize_url(url)
    except ValueError:
        raise ValueError("Адресът на външния модел трябва да започва с https://.") from None
    parts = urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Адресът на външния модел трябва да започва с https:// — иначе текстът и ключът пътуват открити.")
    return url


def _external(before: Stored, service: str | None, url: str | None, key: str | None,
              model: str | None) -> dict[str, object]:
    """Външните услуги след промяната. None — без промяна; празна услуга — никоя не е избрана.

    ``url``, ``key`` и ``model`` са за избраната услуга; запазеното за другите остава."""
    service = before.external_service if service is None else service.strip() or None
    saved = dict(before.external)
    if service is None:
        return {"external_service": None, "external": saved}
    if service not in SERVICES:
        raise ValueError("Няма такава външна услуга.")
    old = saved.get(service, External())
    if SERVICES[service].url:
        address = None
    else:
        address = old.url if url is None else (_external_url(url) if url.strip() else None)
        if address is None:
            raise ValueError("Въведете адреса на външната услуга.")
    if key is None:
        key = old.key if address == old.url else None
    key = key.strip() if key else None
    if key and not all("!" <= c <= "~" for c in key):
        raise ValueError("Ключът за външния модел съдържа недопустими знаци (кирилица или интервал).")
    model = old.model if model is None else model.strip()
    saved[service] = External(url=address, key=key or None, model=model or None)
    return {"external_service": service, "external": saved}


def _new_backup_dir(text: str) -> str:
    """Втората папка трябва да я има и да е извън папката с данните; в нея се прави ``sekretar-backup``."""
    path = Path(text)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Няма такава папка. Включете диска и напишете пълния път, например E:\\Архив.")
    if path.resolve().is_relative_to(_path().parent.resolve()):
        raise ValueError("Втората папка не може да е в папката с данните на приложението.")
    try:
        (path / "sekretar-backup").mkdir(exist_ok=True)
    except OSError as exc:
        raise ValueError(f"В тази папка не може да се пише: {exc.strerror}.") from exc
    return str(path)


def load() -> Settings:
    """Действащите настройки: файлът, после средата, после стойностите по подразбиране."""
    stored = _read()
    env_url = (os.environ.get("SEKRETAR_LLM_BASE_URL") or BASE_URL_DEFAULT).rstrip("/")
    env_model = os.environ.get("SEKRETAR_PROOFREAD_MODEL")
    env_device = os.environ.get("SEKRETAR_ASR_DEVICE")
    base_url = stored.base_url or env_url
    api_key, source = stored.api_key, "настройки"
    if not api_key:
        # Ключът от средата е за адреса от средата.
        api_key, source = (os.environ.get("SEKRETAR_LLM_API_KEY") if base_url == env_url else None), "среда"
    return Settings(
        base_url=base_url,
        api_key=api_key or None,
        key_source=source if api_key else None,
        draft_model=stored.draft_model or os.environ.get("SEKRETAR_LLM_MODEL") or DRAFT_MODEL_DEFAULT,
        proofread_model=stored.proofread_model or env_model or PROOFREAD_MODEL_DEFAULT,
        proofread=bool(env_model) if stored.proofread is None else stored.proofread,
        asr_device=stored.asr_device or (env_device if env_device in get_args(AsrDevice) else "auto"),
        backend=os.environ.get("SEKRETAR_LLM_BACKEND", "openai").lower(),
        second_listener=bool(stored.second_listener),
        second_model=stored.second_model,
        backup_dir=stored.backup_dir,
        external_service=stored.external_service if stored.external_service in SERVICES else None,
        external=stored.external,
    )


def choose_second_model(name: str) -> None:
    _write(_read().model_copy(update={"second_model": name}))


def save(
    *, base_url: str, draft_model: str, proofread_model: str, proofread: bool, asr_device: AsrDevice,
    api_key: str | None = None, backup_dir: str | None = None, second_listener: bool | None = None,
    external_service: str | None = None, external_url: str | None = None,
    external_key: str | None = None, external_model: str | None = None,
) -> Settings:
    """Записва настройките. None — без промяна; празен ``api_key`` или ``backup_dir`` маха запазеното."""
    base_url = normalize_url(base_url)
    draft_model, proofread_model = draft_model.strip(), proofread_model.strip()
    if not draft_model or not proofread_model:
        raise ValueError("Изберете модел за черновата и за корекцията.")
    if api_key is not None:
        api_key = api_key.strip()
        if not all("!" <= c <= "~" for c in api_key):
            raise ValueError("Ключът съдържа недопустими знаци (кирилица или интервал).")
    elif base_url == load().base_url:
        api_key = _read().api_key
    listened = _read().second_listener
    if second_listener and not listened and not available():
        raise ValueError(f"Моделът bgmasr-tiny го няма в папка „{model_dir()}“ — вижте README как се изтегля.")
    external = _external(_read(), external_service, external_url, external_key, external_model)
    before = _read().backup_dir
    chosen = before if backup_dir is None else backup_dir.strip().strip('"') or None
    if chosen and chosen != before:
        chosen = _new_backup_dir(chosen)
    _write(Stored(base_url=base_url, api_key=api_key or None, draft_model=draft_model,
                  proofread_model=proofread_model, proofread=proofread, asr_device=asr_device,
                  second_listener=listened if second_listener is None else second_listener,
                  second_model=_read().second_model, backup_dir=chosen, **external))
    return load()
