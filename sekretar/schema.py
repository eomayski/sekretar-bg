"""Pydantic v2 модели за JSON протокола (стъпка 5 от pipeline-а в CLAUDE.md).

Всички имена на полета са на български, както в официалния формат на протокола.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator
from pydantic.json_schema import SkipJsonSchema

#: Маркер за неясно съдържание — използва се вместо измисляне на информация.
НЕЯСНО = "не е ясно от записа"

#: Видът на протокола се избира за организацията.
ВидПротокол = Literal["резюме", "стенографски"]
РЕЗЮМЕ: ВидПротокол = "резюме"
СТЕНОГРАФСКИ: ВидПротокол = "стенографски"


class Поименно(BaseModel):
    """Кой как е гласувал — отбелязва го секретарят, не моделът."""

    model_config = ConfigDict(extra="forbid")

    за: list[str] = Field(default_factory=list)
    против: list[str] = Field(default_factory=list)
    въздържали: list[str] = Field(default_factory=list)


class Гласуване(BaseModel):
    """Резултат от гласуване по едно решение.

    Бройките са незадължителни: в записа често се казва само „приема се
    единодушно“, без да се броят гласовете. Тогава ``единодушно`` е true, а
    ``за`` остава null — секретарят го попълва по кворума.
    """

    model_config = ConfigDict(extra="forbid")

    за: int | None = Field(default=None, ge=0)
    против: int | None = Field(default=None, ge=0)
    въздържали: int | None = Field(default=None, ge=0)
    единодушно: bool = False
    # SkipJsonSchema: моделът не вижда полето и не го попълва.
    поименно: SkipJsonSchema[Поименно | None] = None


class Изказване(BaseModel):
    """Едно съществено изказване по точка, проследимо до транскрипта.

    ``час`` е времето от началото на реда в транскрипта (``MM:SS`` или
    ``H:MM:SS``), за да може секретарят да чуе изказването в записа. В
    стенографски протокол ``резюме`` е пълният текст на изказването.
    """

    model_config = ConfigDict(extra="forbid")

    час: str
    говорител: str
    резюме: str


class Решение(BaseModel):
    """Едно прието решение по точка — с предложението и гласуването за него.

    ``номер`` (по регистъра на органа) се въвежда от секретаря. ``час`` е
    приблизително кога е гласувано — началото на реда, който моделът е посочил.
    Старите чернови го нямат.
    """

    model_config = ConfigDict(extra="forbid")

    текст: str
    предложение: str | None = None
    гласуване: Гласуване | None = None
    отговорник: str | None = None
    срок: str | None = None
    номер: SkipJsonSchema[str | None] = None
    час: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _старо_поле(cls, data: object) -> object:
        # За кратко моментът се пазеше в „гласувано“; запазен така протокол трябва да се отваря.
        if isinstance(data, dict) and "гласувано" in data:
            data = dict(data)
            voted = data.pop("гласувано")
            data["час"] = data.get("час") or voted
        return data


class Точка(BaseModel):
    """Една точка от дневния реда с обсъждане и приетите решения.

    ``обсъждане`` е кратко обобщение; подробностите са в ``изказвания``.
    По една точка може да има няколко решения (напр. по всяко заявление);
    ако не е прието нито едно, ``решения`` е празен списък.
    """

    model_config = ConfigDict(extra="forbid")

    номер: int = Field(ge=1)
    заглавие: str
    обсъждане: str
    изказвания: list[Изказване] = Field(default_factory=list)
    решения: list[Решение] = Field(default_factory=list)
    # Точката не е от зададения дневен ред: отбелязал я е моделът и чака преглед.
    добавена: SkipJsonSchema[bool] = False
    # С какви думи председателят е преминал към нея — само ако наистина са в записа.
    основание: SkipJsonSchema[str | None] = None


def номерирай_добавените(точки: list[Точка], зададени: int) -> None:
    """Точките извън дневния ред се отбелязват и получават поредни номера след зададените."""
    for номер, точка in enumerate([т for т in точки if т.номер > зададени], start=зададени + 1):
        точка.номер, точка.добавена = номер, True


class Протокол(BaseModel):
    """Цял протокол от заседание на колективен орган."""

    model_config = ConfigDict(extra="forbid")

    вид: ВидПротокол = РЕЗЮМЕ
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

    @model_validator(mode="after")
    def _всички_точки(self, info: ValidationInfo) -> "Протокол":
        """С контекст ``{"брой_точки": N}`` изисква точки 1..N от дневния ред.

        Моделът понякога връща валиден, но недовършен протокол (само първите
        точки) — тогава отговорът се смята за невалиден и се иска нов.
        """
        брой = (info.context or {}).get("брой_точки")
        if брой == 0 and not self.точки:
            raise ValueError("няма нито една точка — без зададен дневен ред точките се определят от транскрипта")
        if брой:
            липсващи = sorted(set(range(1, брой + 1)) - {т.номер for т in self.точки})
            if липсващи:
                raise ValueError(
                    f"липсват точки от дневния ред: {липсващи} — протоколът трябва да има "
                    "по една точка за всеки пункт, дори ако по него не е обсъждано нищо"
                )
        return self