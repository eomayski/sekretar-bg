"""Нови версии на моделите за реч от Hugging Face.

bgmasr-tiny е само файл с данни: новата версия се изтегля, проверява се по контролна сума
и с пробно зареждане и чак тогава се избира; старите остават и може да се върнат.
Основният bgmasr съдържа и програма, която би се изпълнила тук, затова за него само се
казва, че има нова версия. Проверката е по искане — без нея не се излиза в интернет.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from sekretar import second_listener, settings

HUB = "https://huggingface.co"
TINY, MAIN = "monydochev/bgmasr-tiny", "monydochev/bgmasr"
# Не променят разпознаването.
_ABOUT = {"README.md", "LICENSE", "NOTICE", ".gitattributes"}
_MAX_BYTES = 500_000_000


class Файл(BaseModel):
    """Версия на bgmasr-tiny — на диска или публикувана."""

    name: str
    version: int
    bits: int
    size: int


class Installed(BaseModel):
    """Версиите на този компютър; ``chosen`` — с която се чува следващият запис."""

    ready: bool
    chosen: str | None
    models: list[Файл]


class Published(BaseModel):
    """Какво ново има в Hugging Face."""

    # Последната версия е по-нова от изтеглените.
    newer: bool
    # Всички публикувани версии, които ги няма на диска; най-новата и по-точна е първа.
    files: list[Файл]
    # Променените файлове на основния модел; None — не е изтеглен с hf и не може да се сравни.
    main_changed: list[str] | None
    main_date: str


def _file(name: str, size: int) -> Файл:
    version, bits = second_listener.version_of(name)
    return Файл(name=name, version=version, bits=bits, size=size)


def installed() -> Installed:
    folder = second_listener.model_dir()
    names = second_listener.models()
    return Installed(ready=second_listener.available(), chosen=second_listener.pick(settings.load().second_model),
                     models=[_file(n, (folder / n).stat().st_size) for n in names])


def _client() -> httpx.Client:
    return httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": "sekretar"})


def _get(client: httpx.Client, url: str) -> Any:
    response = client.get(url)
    response.raise_for_status()
    return response.json()


def _tree(client: httpx.Client, repo: str) -> tuple[str, str, dict[str, dict[str, Any]]]:
    """Версията на хранилището, датата ѝ и файловете с размер и контролна сума."""
    info = _get(client, f"{HUB}/api/models/{repo}")
    files = _get(client, f"{HUB}/api/models/{repo}/tree/{info['sha']}?recursive=true")
    return info["sha"], info["lastModified"][:10], {f["path"]: f for f in files if f["type"] == "file"}


def _sum(file: dict[str, Any]) -> str:
    return (file.get("lfs") or {}).get("oid") or file["oid"]


def _main_changes(files: dict[str, dict[str, Any]]) -> list[str] | None:
    """Файловете на bgmasr, които се различават от изтеглените (по записаното от ``hf download``)."""
    cache = Path(os.environ.get("SEKRETAR_BGMASR_DIR", "bgmasr")) / ".cache/huggingface/download"
    if not cache.is_dir():
        return None
    changed = []
    for path, file in sorted(files.items()):
        if path in _ABOUT:
            continue
        have = cache / f"{path}.metadata"
        lines = have.read_text(encoding="utf-8").splitlines() if have.exists() else []
        if len(lines) < 2 or lines[1].strip() != _sum(file):
            changed.append(path)
    return changed


def _versions(files: dict[str, dict[str, Any]]) -> list[Файл]:
    """Публикуваните версии, най-новата първа, а от нея — 8-битовата (по-точна, на компютър също толкова бърза)."""
    names = sorted((n for n in files if second_listener.MODEL_NAME.fullmatch(n)), key=second_listener.version_of, reverse=True)
    return [_file(n, files[n]["size"]) for n in names]


def published(client: httpx.Client | None = None) -> Published:
    try:
        with client or _client() as http:
            _, _, tiny = _tree(http, TINY)
            _, date, main = _tree(http, MAIN)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise ValueError("Няма връзка с Hugging Face — опитайте по-късно.") from exc
    versions = _versions(tiny)
    have = second_listener.models()
    last = max((second_listener.version_of(n)[0] for n in have), default=0)
    return Published(newer=bool(versions) and versions[0].version > last, files=[f for f in versions if f.name not in have],
                     main_changed=_main_changes(main), main_date=date)


def _download(name: str, client: httpx.Client) -> None:
    """Файлът отива на мястото си само цял, с вярна контролна сума и ако библиотеката го чете."""
    folder = second_listener.model_dir()
    part = folder / f"{name}.part"
    try:
        sha, _, files = _tree(client, TINY)
        file = files.get(name)
        if file is None or not file.get("lfs"):
            raise ValueError("Тази версия вече не е публикувана.")
        digest, size = hashlib.sha256(), 0
        with client.stream("GET", f"{HUB}/{TINY}/resolve/{sha}/{name}") as response, open(part, "wb") as out:
            response.raise_for_status()
            for chunk in response.iter_bytes(1 << 20):
                size += len(chunk)
                if size > _MAX_BYTES:
                    raise ValueError("Файлът е неочаквано голям и не е изтеглен.")
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != file["lfs"]["oid"]:
            raise ValueError("Файлът се изтегли повреден — опитайте отново.")
        if problem := second_listener.check(part):
            raise ValueError("Тази версия не работи с инсталираната библиотека TinyASR — първо обновете нея (вж. README). "
                             f"Остава досегашната. ({problem[-150:]})")
        part.replace(folder / name)
    except (httpx.HTTPError, KeyError) as exc:
        raise ValueError("Изтеглянето прекъсна — опитайте отново. Остава досегашната версия.") from exc
    except OSError as exc:
        raise ValueError(f"Файлът не може да се запише: {exc.strerror}.") from exc
    finally:
        part.unlink(missing_ok=True)


def remove_others(keep: str) -> Installed:
    """Изтрива изтеглените версии без избраната. ``keep`` е това, което потребителят е видял като избрано."""
    if keep != installed().chosen:
        raise ValueError("Избраната версия междувременно е сменена — презаредете страницата.")
    settings.choose_second_model(keep)  # и когато досега важеше „най-новата“
    for name in second_listener.models():
        if name != keep:
            try:
                (second_listener.model_dir() / name).unlink(missing_ok=True)
            except OSError as exc:
                raise ValueError(f"{name} не може да се изтрие — вероятно в момента се ползва. Опитайте по-късно.") from exc
    return installed()


def choose(name: str, client: httpx.Client | None = None) -> Installed:
    """Избира версия на bgmasr-tiny; ако я няма на диска, първо я изтегля."""
    if not re.fullmatch(second_listener.MODEL_NAME, name):
        raise ValueError("Няма такава версия.")
    if name not in second_listener.models():
        if not second_listener.has_library():
            raise ValueError(f"Библиотеката TinyASR я няма в папка „{second_listener.model_dir()}“ — вижте README.")
        with client or _client() as http:
            _download(name, http)
    settings.choose_second_model(name)
    return installed()
