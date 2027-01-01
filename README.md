# Секретар — чернова на протокол от запис на заседание

От аудио/видео запис на заседание на колективен орган системата съставя
**чернова** на протокол на български. Секретарят я редактира и одобрява —
протоколът е документ с правна сила, системата само предлага.

Подробности за архитектурата и решенията: [CLAUDE.md](CLAUDE.md).

## Инсталиране

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv -e ".[api,dev]"
# bgmasr (ASR) — виж CLAUDE.md, стъпка 2 от pipeline-а
```

По избор — втори модел за реч, който проверява чутото (45 MB, без видеокарта). Включва се от „Настройки“.
Библиотеката му се компилира веднъж в контейнер (за Windows и Linux):

```sh
docker build --output bgmasr-tiny tools/tinyasr
hf download monydochev/bgmasr-tiny bgmasr-tiny-v3-int8.tzf --local-dir bgmasr-tiny
hf download TelegramMessenger/TinyASR models/silero_vad.onnx.gz --local-dir bgmasr-tiny
python -c "import gzip; open('bgmasr-tiny/silero_vad.onnx', 'wb').write(gzip.open('bgmasr-tiny/models/silero_vad.onnx.gz').read())"
```

Нови версии на bgmasr-tiny се проверяват и изтеглят от „Настройки“; старите остават, докато не ги изтриете оттам.
Основният bgmasr съдържа и програма, затова се обновява на ръка, при спряно приложение. Първо запазете старата папка:

```sh
mv bgmasr bgmasr-old
hf download monydochev/bgmasr --local-dir bgmasr
uv pip install --python .venv "./bgmasr[speakers,lm]"
```

След това разпознайте познат запис и го сравнете с предишния резултат, преди да изтриете `bgmasr-old`.

## Пускане

Всичко наведнъж (API, работник и фронтенд в един прозорец) — двоен клик на
`start.cmd` под Windows, `./start.sh` под Linux или:

```sh
cp .env.example .env            # еднократно: ключ за LLM сървъра, видеокарта/процесор
(cd frontend && npm install)    # еднократно
python -m sekretar.run          # http://localhost:5173, спиране с Ctrl+C
```

Unsloth Studio се пуска отделно. Ако приложението вече
върви, второ не се пуска, а се показва как да спрете първото. Базата е
`data/sekretar.db`, записите — в `data/recordings/`.

### Резервно копие

При всяко пускане в `data/backup/` се прави копие на базата, гласовите проби и настройките (без
ключа), ако има промени. Пазят се последните 10 и по едно на месец. То не пази от повреда на диска:
в „Настройки“ изберете втора папка на външен диск — там отиват същите копия и записите. Копията не са
шифровани и съдържат лични данни.

Връща се от „Настройки“ → „Възстанови от копие…“; сегашното състояние първо става ново копие. Копие от
втората папка връща и липсващите записи. При повредена или липсваща база
приложението само тръгва в режим за възстановяване и предлага рестартиране, копие или нова празна база.
Крайна мярка от конзолата, при спряно приложение:

```sh
python -m sekretar.backup --list
python -m sekretar.backup --restore ФАЙЛ
```

### Вид на протокола

Избира се за всяка организация от страницата „Организации“ и важи за следващите чернови:

- **стенографски** — пълните изказвания в пряка реч, почти дословно;
- **резюме** — кратко обсъждане и по 1–2 изречения за изказване.

### Настройки и ръчно пускане

`SEKRETAR_*` се задават в `.env` (чете се само от `sekretar.run`) или в средата.

Ключът, моделите, езиковата корекция и устройството за транскрипция се избират и
от страницата „Настройки“; проверката с втори модел (езикова корекция при резюме, второ
мнение за точките и решенията при стенографски протокол) и устройството — и за отделно заседание. Избраното
там се пази в `data/settings.json` (с ключа — не го споделяйте) и е пред `SEKRETAR_*`.
По желание в „Настройки“ → „Външен модел“ се избира услуга (Gemini, OpenAI, Claude, Mistral, OpenRouter или друга във
формата на OpenAI) с ваш ключ. Тя се ползва само за заседанията, за които е отметната: тогава текстът с имената отива към нея.
При обновяване от по-стара версия изпълнете отново `uv pip install --python .venv -e ".[api,dev]"`.
API-то няма вход с парола: не го отваряйте към мрежата.

Локален LLM (Unsloth Studio / llama.cpp / Ollama) с OpenAI-съвместимо API:

```sh
export SEKRETAR_LLM_BASE_URL=http://127.0.0.1:8888/v1
export SEKRETAR_LLM_MODEL=unsloth/Qwen4-35B-A3B-GGUF
export SEKRETAR_LLM_API_KEY=...            # ако сървърът иска ключ
export SEKRETAR_PROOFREAD_MODEL=unsloth/gemma-4-26B-A4B-it-GGUF   # по желание — езикова корекция
```

При Unsloth Studio работникът сам сменя модела: освобождава видеокартата преди
транскрипцията (освен при `SEKRETAR_ASR_DEVICE=cpu`) и зарежда нужния модел преди
черновата и корекцията, с контекст `SEKRETAR_LLM_CONTEXT` (65536). Моделите трябва
да са изтеглени. При други сървъри (Ollama, llama.cpp) не пипа нищо.

База: SQLite (`data/sekretar.db`) по подразбиране или PostgreSQL:

```sh
docker compose up -d
export SEKRETAR_DATABASE_URL=postgresql+psycopg://sekretar:sekretar@localhost:5432/sekretar
```

API и работник (два процеса):

```sh
uvicorn sekretar.api:app --port 8000
python -m sekretar.worker
```

Документация на API-то: http://localhost:8000/docs

Редактор за секретаря (React + Vite), с прокси към API-то на порт 8000:

```sh
cd frontend
npm install
npm run dev        # http://localhost:5173
```

Записите, транскриптите, протоколите и гласовите отпечатъци са лични данни —
пазят се в `data/` (извън git).

## Лиценз на използвани модели

Разпознаването на реч използва **bgmasr** (`monydochev/bgmasr`,
https://huggingface.co/monydochev/bgmasr) — лиценз MIT, © авторите на bgmasr.
Проверката с втори модел за реч използва **bgmasr-tiny** (`monydochev/bgmasr-tiny`,
https://huggingface.co/monydochev/bgmasr-tiny) и библиотеката **TinyASR** (https://github.com/dkaraush/tinyasr) —
лиценз Apache 2.0. Откриването на реч е със **Silero VAD** (https://github.com/snakers4/silero-vad) — лиценз MIT.
