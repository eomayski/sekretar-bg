"""Версия на протокола за публикуване: хората извън органа са с инициали („Н.Т.“).

Имената се намират с код, не с модел: същият протокол дава същия резултат, веднага и без
интернет. Всичко, което прилича на име и не е на член на органа, се съкращава само;
секретарят може да върне отделни имена. Затова при съмнение се съкращава — излишни
инициали се виждат, а пропуснато име е публикувани лични данни. Думите с главна буква,
които не приличат на име, остават и се показват отделно. Запазеният протокол не се променя.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel

from sekretar.schema import Протокол

Избор = Literal["пълно", "съкрати"]

_FIRST = set("""
Аврам Адам Адриан Адриана Албена Александра Александрина Александър Алекси Алексей Алина Анастас Анастасия Анатолий Ангел
Ангелина Андон Андреана Андрей Андриана Анелия Анета Ани Анита Анна Антон Антоан Антоанета Антония Апостол Ася Асен Асенка
Атанас Атанаска Аделина Биляна Бисер Бисера Благой Благовест Богдан Богдана Богомил Божидар Божана Бойко Бойка Борис
Борислав Борислава Боряна Боян Бояна Бранимир Валентин Валентина Валери Валерия Валя Ваня Варбан Василена Васил Василка
Васко Велизар Велислав Велислава Величка Величко Венелин Венера Венета Венцислав Венцислава Вера Верка Веселин Веселина
Веселка Весела Виктор Виктория Виолета Виолина Виргиния Владимир Владислав Владислава Владимира Влади Войн Вълчо Върбан Въто
Габриела Габриел Галина Галин Галя Ганка Ганчо Гергана Герган Георги Гео Герасим Гинка Гошо Грета Григор Гриша Даниел
Даниела Данаил Дарина Дафинка Деница Денислав Денис Десислав Десислава Диана Диляна Димитрина Димитринка Димитър Димо Димчо
Динко Добрин Добринка Добромир Добромира Дойчин Донка Дончо Дора Дочка Драгомир Ева Евгени Евгений Евгения Евелин Евелина
Екатерина Елена Елеонора Елица Елиза Елисавета Емануил Емил Емилия Емилиян Емилияна Желязко Живко Жана Жасмина Жени Жулиета
Захари Здравка Здравко Златан Златина Златимир Златка Златко Зоя Зорница Ива Ивайла Ивайло Иван Иванка Ивана Иванина Ивелин
Ивелина Иво Игнат Илиан Илиана Илия Илиян Илияна Илка Ина Ира Ирена Ирина Искра Йоана Йоан Йовка Йовко Йолина Йонка Йордан
Йорданка Йосиф Калина Калин Калоян Камелия Камен Каролина Катерина Катя Кети Кина Кирил Кирилка Клара Климент Константин
Константина Косьо Коста Костадин Костадинка Красимир Красимира Красен Кремена Кристина Кристиан Кристиян Кристияна Крум Кръстьо
Лазар Лали Лара Лена Леа Лидия Лили Лиляна Лилия Лора Лозан Лозана Луиза Любен Любомир Любомира Любка Любов Людмил Людмила
Магдалена Мадлен Маргарита Маргарит Мариана Мариан Мариета Марияна Мариян Мариела Марин Марина Марио Мария Марийка Мартин
Мартина Марта Матей Мая Меги Методи Милан Милена Мила Милица Милко Милчо Минка Минко Мира Мирела Мирена Мирослав Мирослава
Митко Митка Михаил Михаела Михайл Моника Момчил Надежда Надя Найден Наталия Наталия Наташа Невена Неделчо Недялка Недялко
Нели Нейко Несрин Николай Николета Никола Николина Николинка Никол Никифор Нина Нона Огнян Ованес Олга Орлин Павел Павлина
Паулина Панайот Пенка Пенчо Пепа Петя Петър Петьо Петко Петрана Пламен Пламена Полина Поля Преслав Преслава Радина Радка
Радко Радослав Радослава Радостин Радостина Райна Райчо Рая Ралица Рангел Рени Ренета Ренета Рита Росен Росица Роза Румен
Румяна Румен Руска Руси Рая Сава Сабина Светла Светлана Светлин Светлозар Светослав Светослава Севда Севдалин Севдалина
Силвия Силвана Силвио Симеон Симона Симон Славена Слави Славка Славчо Славяна Снежана Снежанка Снежина Соня София Софка
Спас Спаска Станимир Станимира Станислав Станислава Станка Станчо Стела Стелиан Стелиян Стефан Стефани Стефания Стефка Стоил
Стоимен Стойка Стойко Стойчо Стоян Стоянка Сузана Таня Татяна Теменужка Теодор Теодора Тереза Тодор Тодорка Тома Тони
Траян Трифон Тихомир Тихомира Ути Филип Филипа Фани Фатме Хасан Христина Христо Христомир Християн Християна Христофор Цанка
Цанко Цвета Цветан Цветана Цветанка Цветелин Цветелина Цветомир Цветомира Ценимир Ценка Ценко Цоня Чавдар Чудомир Юлиан
Юлиана Юлиян Юлияна Юлия Юри Юрий Явор Яна Яни Янко Янка Яница Янислав Ясен Ясмина Айше Али Ахмед Мехмед Мустафа Осман
Исмаил Ибрахим Юсеин Халил Айдън Севгин Ердинч Матиас Ана Дарена Йонко Данчо Божидарка Краси Неслав Ненка Ненчо Пеньо Генчо Генка Иглика Ралина Лъчезар Лъчезара Младен Младенка Огняна Румяна Стамен Стамена Тинка Христина Цветан Върбинка Вихра Деян Деяна Дилян Ивет Йоанна Лилян Любослав Радосвет Самуил Теофил Филип Яким Яким Джон Майкъл Ханс Жан Пол Мари Анне
""".split())
# Имена, които са и обикновени думи: в началото на изречение не стигат, за да е име.
_COMMON = {"Вера", "Надежда", "Любов", "Роза", "Искра", "Цвета", "Мая", "Мира", "Поля", "Калина", "Камен", "Ясен", "Явор", "Весела",
           "Светла", "Бисер", "Красен", "Радина", "Златка", "Али", "Мари", "Пол", "Леа", "Мила", "Спас", "Ина", "Ангел", "Марта",
           "София", "Ани", "Ути", "Ира", "Войн", "Слави", "Руска", "Руси", "Севда", "Сава", "Рая"}
_SURNAME = re.compile(r"[А-Я][а-я]+(?:ов|ова|ови|ев|ева|еви|ьов|ьова|йов|йова|ски|ска|цки|цка|чки|чка|шки|шка|ин|ина|ишки|ич|оглу|ян|ков|кова)")
_TITLE = re.compile(
    r"(?:адв\.|адвокат(?:а|ът|ката|ка)?|колегата|колежката|колега|колежке|г-н|г-жа|г-ца|господин|господинът|госпожа|госпожо|"
    r"д-р|доц\.|проф\.|съдия(?:та)?|прокурор(?:ът|а)?|нотариус|инж\.|лицето|името)\s+$", re.IGNORECASE)
# След тях главната буква е на място или улица.
_PLACE_BEFORE = re.compile(r"(?:\bул\.|\bбул\.|\bпл\.|\bж\.к\.|\bкв\.|\bгр\.|\bград|\bс\.|\bобл\.|\bобщина|\bобласт|\bулица|\bбулевард|\bхотел|\bзала)\s*[„“\"]?$",
                           re.IGNORECASE)
_NOT_NAMES = set("""
България Българи Европа София Пловдив Варна Бургас Русе Плевен Добрич Шумен Перник Хасково Ямбол Пазарджик Благоевград Търново Враца Габрово
Видин Монтана Кърджали Кюстендил Ловеч Разград Силистра Сливен Смолян Търговище Страсбург Люксембург Брюксел Виена Берлин Париж Лондон
Асеновград Дупница Ботевград Самоков Петрич Сандански Свищов Казанлък Троян Карлово Елин Румъния Гърция Турция Сърбия Македония Франция
Германия Италия Испания Полша Украйна Русия Австрия Белгия Англия Великобритания Америка Швейцария Унгария Чехия Словения Хърватия
Конституция Конституцията Закон Законът Закона Закони Кодекс Кодексът Кодекса Наредба Наредбата Правилник Правилникът Протокол Протокола
Бог Боже Господ Коледа Великден Фейсбук Гугъл Зуум Скайп Вайбър Януари Февруари Март Април Май Юни Юли Август Септември Октомври Ноември Декември
Един Една Причина Година Малка Малки Голяма Трима Двама Такива Нови Нова Готови Първа Първи Втора Моля Картина Истина Истински Човешки
Български Българска Българска Европейски Европейска Софийски Софийска Пловдивски Варненски Бургаски Градски Градска Районна Общински Общинска
Държавни Адвокатски Адвокатска Юридически Юридическа Граждански Гражданска Наказателни Съдебни Политически Практически Фактически Технически
Исторически Логически Автоматически Всички Някои Никакви Всякакви Какви Каква Каков Такава Такова Именно Отговори Половина Роднина Средна
Малцина Мнозина Остави Направи Постави Представи Подготви Появи Прави Здрави Добави Забрави Спестови
Херцеговина Босна Министър Министърът Старозагорска Старозагорски Благоевградски Благоевградска Русенски Русенска Плевенски Плевенска Врачански Черноморски
Висш Висша Център Колеги Колега Хайде Загора Стара Рим Милано Витоша Република Женева Хага Мадрид Прага Будапеща Атина Солун Истанбул Анкара Москва Киев Белград Скопие Букурещ
""".split())
# Преди име в началото на изречение; всичко друго непознато там се смята за част от името.
_LEAD = set("""
Адвокат Адвокатът Адвокатката Адвоката Колегата Колежката Господин Госпожа Госпожица Доктор Професор Съдия Съдията Прокурор Председателят Председател
Благодаря Заповядайте Заповядай Уважаеми Уважаема Скъпи Скъпа Здравейте Моля Добре Да Не Но И А Аз Ти Той Тя Ние Вие Те Това Този Тази Тези Ето Само Също
Дали Ако Когато Както Като За От До На По При Със Със Без След Преди Срещу Според Относно Че Защото Значи Така Тук Там Сега После Накрая Първо Второ
Предлагам Избира Назначава Определя Вписва Отписва Освобождава Приема Одобрява Отхвърля Упълномощава Възлага Уважава Оставя Допуска Командирова
Секретар Секретарят Нотариус Гражданинът Лицето Молителят Жалбоподателят Заявителят Кандидатът Докладчик Докладва Каза Поздравления Честито
""".split())
# Институции и прилагателни от имената им — не са хора и не се показват за преглед.
_OFFICIAL = re.compile(r".+(?:ския|ският|ската|ското|ските|ния|ният|ната|ното|ните|ция|цията|ции|циите|ство|ството|ът|ите)")
# С главни букви — само ако е познато име: иначе е съкращение или заглавие.
_WORD = re.compile(r"(?<![А-Яа-я-])(?:[А-Я][а-я]+|[А-Я]{3,})(?:-(?:[А-Я][а-я]+|[А-Я]{3,}))*(?![А-Яа-я])")
_LATIN = re.compile(r"(?<![A-Za-z@.])[A-Z][a-z]{2,}(?![A-Za-z@]|\.[a-z])")
_RUN = re.compile(rf"{_WORD.pattern}(?:[ \u00a0]+{_WORD.pattern}){{0,3}}")
_PERSONAL = {
    "ЕГН": re.compile(r"(?<![\d/№.])\d{2}[0-5]\d[0-3]\d{5}(?![\d/])"),
    "телефон": re.compile(r"(?<![\d/])(?:\+359|0)[ /-]?8[789]\d(?:[ -]?\d){6}(?!\d)"),
    "имейл": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+\w"),
}
ЗАЛИЧЕНО = "[заличено]"


class Име(BaseModel):
    """Ред от списъка: какво е намерено и как излиза в публичната версия."""

    име: str
    става: str
    вид: Literal["име", "данни", "дума"]
    съкратено: bool
    # „организация“ — изборът важи за всички заседания; None — по подразбиране.
    избор: Literal["заседание", "организация"] | None = None
    брой: int
    пример: str
    # Фамилията е и на човек с пълно име: самостоятелната остава, защото се чете като негова.
    съименник: bool = False


def _parts(name: str) -> list[str]:
    return [p for p in re.split(r"[\s\u00a0]+", name.strip()) if p]


def _normal(word: str) -> str:
    return "-".join(p.capitalize() if p.isupper() else p for p in word.split("-"))


def _basic(part: str) -> str:
    """„Стефане“ → „Стефан“."""
    return part[:-1] if part.endswith("е") and part not in _FIRST and part[:-1] in _FIRST else part


def initials(name: str) -> str:
    """„Нина Тодорова“ → „Н.Т.“; при двойна фамилия — и двете букви."""
    return "".join(f"{p[0].upper()}." for p in re.split(r"[\s\u00a0-]+", name.strip()) if p)


def _texts(протокол: Протокол) -> list[str]:
    """Свободният текст — там имената се търсят."""
    return [t for точка in протокол.точки for t in (
        точка.заглавие, точка.обсъждане, *(и.резюме for и in точка.изказвания),
        *(x for р in точка.решения for x in (р.текст, р.предложение, р.отговорник, р.срок) if x))]


def _labels(протокол: Протокол) -> list[str]:
    """Полетата, в които стои само име."""
    names = []
    for точка in протокол.точки:
        names += [и.говорител for и in точка.изказвания]
        for р in точка.решения:
            if р.гласуване and р.гласуване.поименно:
                v = р.гласуване.поименно
                names += [*v.за, *v.против, *v.въздържали]
    return [n for n in names if not n.startswith("SPEAKER_")]


def _starts(text: str, at: int) -> bool:
    """Главната буква е заради началото на изречение, реплика или цитат."""
    before = text[max(0, at - 40):at].rstrip(" \u00a0")
    if not before or before[-1] in ".?!:\n–-„“\"(…":
        # „адв. Петров“, „чл. Х“: точката е от съкращение.
        return not re.search(r"(?:^|[\s(])(?:адв|доц|проф|инж|г|гр|ул|св|т|д)\.$", before)
    return False


class Имена:
    """Намира имената в един протокол и решава как излиза всяко."""

    def __init__(self, протокол: Протокол, пълни: Iterable[str], избори: dict[str, Избор] | None = None,
                 винаги: dict[str, Избор] | None = None):
        self.протокол = протокол
        self.пълни = [n for n in dict.fromkeys(" ".join(_parts(n)) for n in пълни) if n]
        self.избори, self.винаги = избори or {}, винаги or {}
        # Посочените от секретаря: имена, които кодът сам не е познал.
        self._forced = {p for n, c in {**self.винаги, **self.избори}.items() if c == "съкрати" for p in _parts(n)}
        self._kept = {w for n in self.пълни for p in _parts(n) for w in (p, *p.split("-"))}
        texts = _texts(протокол)
        self._lower = {w for t in texts for w in re.findall(r"(?<![\w-])[а-я]+", t)}
        labels = [n for n in dict.fromkeys(_labels(протокол)) if n not in self.пълни]
        # Думите, които някъде са сигурно част от име; по тях се познават и в началото на изречение.
        self._sure = {p for n in labels for p in _parts(n)} | self._forced
        for t in texts:
            for m in _RUN.finditer(t):
                words = [_normal(w) for w in _parts(m.group()) if not w.isupper()]
                before = t[max(0, m.start() - 40): m.start()]
                if not _starts(t, m.start()) and not _PLACE_BEFORE.search(before):
                    titled = bool(_TITLE.search(before))
                    self._sure |= {w for i, w in enumerate(words) if self._nameish(w) or (titled and i == 0 and w not in _NOT_NAMES)}
        found: Counter[str] = Counter(labels)
        self._example: dict[str, str] = {}
        self._words: Counter[str] = Counter()
        for t in texts:
            for start, end, name in self._find(t, collect=True):
                found[name] += 1
                self._example.setdefault(name, t[max(0, start - 50): end + 50].replace("\n", " ").strip())
            for m in _LATIN.finditer(t):
                self._words[m.group()] += 1
                self._example.setdefault(m.group(), t[max(0, m.start() - 50): m.end() + 50].replace("\n", " ").strip())
        self._full = self._resolve(found)
        self._count: Counter[str] = Counter()
        for name, n in found.items():
            self._count[self._full[name]] += n

    def _nameish(self, word: str) -> bool:
        if word in _NOT_NAMES:
            return False
        return any(_basic(p) in _FIRST or (_SURNAME.fullmatch(p) and p.lower() not in self._lower) for p in word.split("-"))

    def _find(self, text: str, collect: bool = False) -> Iterable[tuple[int, int, str]]:
        """Имената в текста: начало, край и самото име."""
        for m in _RUN.finditer(text):
            words = [(w.start() + m.start(), w.end() + m.start(), _normal(w.group())) for w in _WORD.finditer(m.group())]
            caps = [w.group().isupper() for w in _WORD.finditer(m.group())]
            before = text[max(0, m.start() - 40): m.start()]
            if _PLACE_BEFORE.search(before) or words[0][2] in ("Свети", "Света") or re.search(r"\b[Сс]в\.\s*$", before):
                continue
            first = _starts(text, m.start())
            titled = bool(_TITLE.search(before))

            def surname(word: str) -> bool:
                return bool(_SURNAME.fullmatch(word)) and word not in _NOT_NAMES and word.lower() not in self._lower

            def belongs(i: int) -> bool:
                word = words[i][2]
                if word in self._forced:
                    return True
                if caps[i]:
                    return word in self._sure or word in self._kept or word in _FIRST or (titled and i == 0 and surname(word))
                if word in self._sure or word in self._kept:
                    # „Вера“, „Надежда“ в началото на изречение може да са обикновени думи.
                    return not (first and i == 0 and word in _COMMON and len(words) == 1)
                if i == 0 and first:
                    return self._nameish(word) and (word not in _COMMON or len(words) > 1)
                return self._nameish(word) or (titled and i == 0 and word not in _NOT_NAMES)

            own = [belongs(i) for i in range(len(words))]
            # Непозната дума до име („Ана Веселинова“, „Матиас Гомар“) е част от него.
            for i in reversed(range(len(words) - 1)):
                word = words[i][2]
                if own[i + 1] and not own[i] and not caps[i] and word not in _NOT_NAMES and word not in _LEAD:
                    # „Дойде Румен Петков“: началото на изречение не е име, щом след него има собствено.
                    own[i] = not (i == 0 and first and (word.lower() in self._lower or words[1][2] in _FIRST))
            i = 0
            while i < len(words):
                if not own[i]:
                    if collect and not (first and i == 0) and not caps[i] and self._odd(words[i][2]):
                        self._words[words[i][2]] += 1
                        self._example.setdefault(words[i][2], text[max(0, words[i][0] - 50): words[i][1] + 50].replace("\n", " ").strip())
                    i += 1
                    continue
                j = i
                while j + 1 < len(words) and not caps[j + 1] and (own[j + 1] or words[j + 1][2] not in _NOT_NAMES) or (
                        j + 1 < len(words) and caps[j + 1] and (own[j + 1] or surname(words[j + 1][2]))):
                    # „Братоев Галина Пенчева“ — двама души без запетая.
                    if words[j + 1][2] in _FIRST and words[j][2] not in _FIRST and _SURNAME.fullmatch(words[j][2]):
                        break
                    j += 1
                yield words[i][0], words[j][1], " ".join(w for _, _, w in words[i: j + 1])
                i = j + 1

    def _odd(self, word: str) -> bool:
        """За списъка с други думи: нито институция, нито дума, която в протокола се среща и с малка буква."""
        return word not in _NOT_NAMES and word.lower() not in self._lower and not _OFFICIAL.fullmatch(word)

    def _resolve(self, found: Counter[str]) -> dict[str, str]:
        """Кратко споменаване → пълното име („Петков“ → „Румен Петков“), ако е само едно такова."""
        everyone = [*self.пълни, *(n for n in found if len(_parts(n)) > 1)]
        result = {}
        for name in found:
            parts = [_basic(p) for p in _parts(name)]
            if name in self.пълни:
                result[name] = name
                continue
            own = [n for n in self.пълни if set(parts) <= {w for p in _parts(n) for w in (p, *p.split("-"))}]
            if own:
                result[name] = own[0]
                continue
            longer = [n for n in everyone if len(_parts(n)) > len(parts) and set(parts) <= set(_parts(n))]
            result[name] = longer[0] if len({(_parts(n)[0], _parts(n)[-1]) for n in longer}) == 1 else name
        return result

    def _choice(self, name: str) -> tuple[Избор | None, Literal["заседание", "организация"] | None]:
        if name in self.избори:
            return self.избори[name], "заседание"
        if name in self.винаги:
            return self.винаги[name], "организация"
        return None, None

    def _shortened(self, name: str, default: bool = True) -> bool:
        choice, _ = self._choice(name)
        return default if choice is None else choice == "съкрати"

    def списък(self) -> list[Име]:
        rows = []
        for name, count in self._count.items():
            if name not in self.пълни:
                rows.append(Име(име=name, става=initials(name), вид="име", съкратено=self._shortened(name),
                                избор=self._choice(name)[1], брой=count, пример=self._example.get(name, ""),
                                съименник=len(_parts(name)) > 1 and _parts(name)[-1] in self._kept))
        for kind, pattern in _PERSONAL.items():
            for value, count in Counter(m.group() for t in _texts(self.протокол) for m in pattern.finditer(t)).items():
                rows.append(Име(име=value, става=ЗАЛИЧЕНО, вид="данни", съкратено=self._shortened(value),
                                избор=self._choice(value)[1], брой=count, пример=kind))
        for word, count in self._words.items():
            if word not in self._count:
                rows.append(Име(име=word, става=initials(word), вид="дума", съкратено=self._shortened(word, False),
                                избор=self._choice(word)[1], брой=count, пример=self._example.get(word, "")))
        return sorted(rows, key=lambda r: (["име", "данни", "дума"].index(r.вид), r.име))

    def име(self, name: str) -> str:
        """Име от отделно поле (говорител, глас, подпис)."""
        return name if not name or name.startswith("SPEAKER_") else self._name(" ".join(_parts(name)))

    def _name(self, name: str) -> str:
        full = self._full.get(name, name)
        return name if full in self.пълни or not self._shortened(full) else initials(full)

    def _text(self, text: str) -> str:
        edits = [(a, b, self._name(name)) for a, b, name in self._find(text)]
        for pattern in _PERSONAL.values():
            edits += [(m.start(), m.end(), ЗАЛИЧЕНО) for m in pattern.finditer(text) if self._shortened(m.group())]
        edits += [(m.start(), m.end(), initials(m.group())) for m in _LATIN.finditer(text) if self._shortened(m.group(), False)]
        out, last = [], 0
        for start, end, new in sorted(edits, key=lambda e: (e[0], -e[1])):
            if start >= last:
                out += [text[last:start], new]
                last = end
                # „Н.Т.“ в края на изречение: без втора точка.
                if new.endswith(".") and text[end: end + 1] == "." and text[end: end + 2] != "..":
                    last += 1
        return "".join(out) + text[last:]

    def приложи(self) -> Протокол:
        result = self.протокол.model_copy(deep=True)
        for точка in result.точки:
            точка.заглавие, точка.обсъждане = self._text(точка.заглавие), self._text(точка.обсъждане)
            точка.основание = None
            for и in точка.изказвания:
                и.говорител, и.резюме = self.име(и.говорител), self._text(и.резюме)
            for р in точка.решения:
                р.текст = self._text(р.текст)
                р.предложение = р.предложение and self._text(р.предложение)
                р.отговорник = р.отговорник and self._text(р.отговорник)
                р.срок = р.срок and self._text(р.срок)
                if р.гласуване and (v := р.гласуване.поименно):
                    v.за, v.против, v.въздържали = ([self.име(n) for n in names] for names in (v.за, v.против, v.въздържали))
        return result
