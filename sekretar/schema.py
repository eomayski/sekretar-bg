"""Pydantic v2 модели за JSON протокола (стъпка 5 от pipeline-а в CLAUDE.md).

Всички имена на полета са на български, както в официалния формат на протокола.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: Маркер за неясно съдържание — използва се вместо измисляне на информация.
НЕЯСНО = "не е ясно от записа"


class Гласуване(BaseModel):
    """Резултат от гласуване по точка от дневния ред."""

    model_config = ConfigDict(extra="forbid")

    за: int = Field(ge=0)
    против: int = Field(ge=0)
    въздържали: int = Field(ge=0)


class Изказване(BaseModel):
    """Едно съществено изказване по точка, проследимо до транскрипта.

    ``час`` е времето от началото на реда в транскрипта (``MM:SS`` или
    ``H:MM:SS``), за да може секретарят да чуе изказването в записа.
    """

    model_config = ConfigDict(extra="forbid")

    час: str
    говорител: str
    резюме: str


class Точка(BaseModel):
    """Една точка от дневния реда с обсъждане, предложение и решение.

    ``обсъждане`` е кратко обобщение; подробностите са в ``изказвания``.
    """

    model_config = ConfigDict(extra="forbid")

    номер: int = Field(ge=1)
    заглавие: str
    обсъждане: str
    изказвания: list[Изказване] = Field(default_factory=list)
    предложение: str | None = None
    гласуване: Гласуване | None = None
    решение: str | None = None
    отговорник: str | None = None
    срок: str | None = None


class Протокол(BaseModel):
    """Цял протокол от заседание на колективен орган."""

    model_config = ConfigDict(extra="forbid")

    орган: str
    дата: str
    присъстващи: list[str]
    отсъстващи: list[str]
    точки: list[Точка]

    @model_validator(mode="after")
    def _уникални_номера(self) -> "Протокол":
        номера: list[int] = [т.номер for т in self.точки]
        дублирани = {n for n in номера if номера.count(n) > 1}
        if дублирани:
            raise ValueError(f"номера на точките трябва да са уникални, повторени: {sorted(дублирани)}")
        return self