# Работен процес: локален модел като агент за код, Claude като проверяващ

Локален модел (Qwen4-35B-A3B през Unsloth Studio) пише кода в отделен worktree.
Claude Code пише заданията, проверява резултата и прави commit. Само човекът
решава какво влиза в `main`.

Инструкции за Claude Code: изпълни стъпки 1–4, пусни пробна задача и докладвай.

## 1. Провери Unsloth Studio

```bash
curl -s http://127.0.0.1:8888/v1/models
```

Трябва да има модел със `"loaded": true`. Ако Unsloth е на друга машина,
използвай `UNSLOTH_STUDIO_URL=http://<адрес>:8888` и поискай от човека API ключ.
Ключът се създава в Studio с „Create an API key“.

## 2. Вземи средата за Claude Code от Unsloth

```bash
unsloth start claude --model unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS --no-launch
```

Командата генерира ключ `sk-uns…` и извежда `unset`/`export` редове и команда
`claude ... --settings <файл>`.

- Запиши `unset`/`export` редовете в env файл в scratchpad-а, с `chmod 600`.
  Никога не показвай ключа в отговорите и не го записвай в git.
- Не измисляй собствен `ANTHROPIC_AUTH_TOKEN`: Unsloth отговаря с
  `401 Invalid token payload`.

## 3. Отделен worktree и venv

```bash
git worktree add ../sekretar-bg-qwen -b qwen/task-N
cd ../sekretar-bg-qwen
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

Моделът работи само там и не пипа `main`.

## 4. Скрипт за пускане

`run-qwen.sh` в scratchpad-а. Замени `<ENV>`, `<SETTINGS>` и `<WORKTREE>`:

```bash
#!/bin/bash
# употреба: run-qwen.sh <файл-със-задача> <лог>
set -a; . <ENV>; set +a
cd <WORKTREE>
exec timeout 3600 claude -p "$(cat "$1")" --model "$ANTHROPIC_MODEL" \
  --exclude-dynamic-system-prompt-sections --settings <SETTINGS> \
  --permission-mode acceptEdits \
  --allowedTools "Read,Write,Edit,Glob,Grep,Bash(.venv/bin/pytest:*),Bash(.venv/bin/python:*),Bash(ls:*),Bash(mkdir:*)" \
  --disallowedTools "Agent,WebFetch,WebSearch" \
  --output-format stream-json --verbose > "$2" 2>&1
```

Пускай го във фонов режим и изчакай известието, без да проверяваш периодично.
Обобщението е в последния ред на лога (полета `result`, `num_turns`,
`duration_ms`, `is_error`).

## 5. Цикъл за всяка задача

1. **Задание** на английски, във файл: кои файлове, точни сигнатури, кои
   тестове. Винаги включвай „не прави commit“, „без нови пакети“ и „без мрежа
   в тестовете“. Задачите да са малки и ясно описани: 35B-A3B модел се лута
   при неясно задание.
2. **Български текстове**, които са критични за качеството (системни промптове,
   етикети в UI), пише Claude. В заданието моделът трябва да ги копира дословно.
   Qwen прави правописни грешки на български: „Дадай“, „дублирати“, „въпросване“.
3. **Проверка:**
   - пусни тестовете сам;
   - провери граничните случаи, които моделът сам не покрива, например празен
     (`content: null`) или отрязан отговор от LLM;
   - където има смисъл, пусни кода срещу истинския модел и сравни резултата
     с входните данни, за да хванеш измислени факти.
4. **Поправки:** големите връщай на модела като ново задание (`task-Nb`).
   Дребните оправяй сам, защото е по-евтино от нов кръг.
5. **Commit** на клона `qwen/task-N`. В `main` слей само след изрично одобрение
   на човека, с `git merge --ff-only`.

Спестяването спрямо това Claude да пише кода само е частично. Най-голямо е при
големи механични задачи, където прегледът е много по-кратък от писането.

## 6. По желание: Unsloth MCP

Дава на Claude управление на Unsloth: `load_model`, `unload_model`,
`list_models`, `chat`, `analyze_audio`, `transcribe` и др. Полезно е за eval-а,
за да се сменят моделите автоматично (Qwen ↔ Gemma).

```bash
claude mcp add --transport http --scope local unsloth-studio \
  http://127.0.0.1:8888/mcp/ --header "Authorization: Bearer <ключа от стъпка 2>"
```

## Известни особености

- **Фиксиране на квантизацията:** моделът трябва да е зареден по име на
  хранилище (`unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS`), а не от път. Иначе при
  презареждане може да се вземе друга квантизация и резултатите от eval-а да
  не са сравними.
- Qwen „мисли“ на английски (`reasoning_content`), но отговаря на български.
  Не ползвай `temperature: 0` в режима с мислене, защото може да се зацикли.
- Ако моделът изчерпа лимита на токените, докато мисли, сървърът връща
  `content: null`. `OpenAICompatClient` го превръща в `LlmError`.
- Съществуват `unsloth start claude --as-subagent` и `--auto-route` (плъгин
  с MCP инструмент `unsloth_agent`). Не ги ползваме, защото не дават изолиран
  worktree и ограничен списък от команди.
- Хардуерната секция в CLAUDE.md описва първоначалния лаптоп (RTX 3060 Ti,
  8 GB). На друга машина провери колко VRAM има и избери квантизация според нея.
