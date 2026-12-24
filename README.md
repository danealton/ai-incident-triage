# AI Incident & Bug Triage

Сквозной проект курса **Edge of Tomorrow** (трек 1 — SaaS Backend), недели 1–5.
Ментор — [@larchanka](https://github.com/larchanka). Ревью идёт по спецификациям, код не показываем.

Сервис принимает багрепорты/алерты, сопоставляет их с логами, документацией
и кодовой базой и предлагает первичное решение, теги и ответственного инженера.
Сейчас: HTTP API, in-memory хранилище, триаж моделью (облако или Ollama) с
fallback на правиловые эвристики. RAG подключается на неделе 4.

## Дорожная карта

- **Неделя 1 (Done):** HTTP API каркас, базовые модели, in-memory store, эвристический триаж, `make check`
- **Неделя 2 (Done):** TDD и устойчивое ядро: статусы жизненного цикла инцидента, сохранение результата триажа, изоляция стора через DI; хранилище in-memory, БД (SQLite/SQLModel) отложена — DI позволит заменить стор без правок эндпоинтов
- **Неделя 3 (Done):** Интеграция LLM: ответ по JSON Schema, read-only инструменты, поток SSE, fallback на эвристики — [ADR-0002](docs/adr/0002-llm-adapter.md)
- **Неделя 4:** RAG и инструменты: поиск по истории похожих инцидентов и документации, MCP-интеграция (GitHub/Slack/Jira)
- **Неделя 5:** Evals & Benchmarks: датасет инцидентов, метрики точности триажа (Precision/Recall назначения), нагрузочные смоук-тесты

## Требования

- Python 3.15+, [uv](https://docs.astral.sh/uv/)
- `make`

## Быстрый старт

```bash
make install            # зависимости + .venv, git-хуки из .githooks/
cp .env.example .env    # конфиг
make api-key TENANT=dev # ключ клиента; напечатанную строку TRIAGE_API_KEYS=… — в .env, без неё сервис не стартует
make check              # быстрый гейт перед коммитом: ruff, mypy, pytest с покрытием, context/
make check-full         # + мутации (mutmut, cosmic-ray) — перед пушем в PR, его же гоняет CI
make dev                # uvicorn --factory --reload на :8000, настройки из .env
```

Тестам и гейтам ключ и модель не нужны: вместо провайдера — фейк транспорта.

## Триаж моделью

По умолчанию триажат эвристики. Модель включает `TRIAGE_TRIAGER=llm` в `.env`;
все переменные — в [.env.example](.env.example).

**Ollama**, ключ провайдера не нужен:

```bash
ollama serve            # если ещё не запущена; в отдельном терминале
ollama pull qwen3:8b
TRIAGE_TRIAGER=llm TRIAGE_LLM_REASONING_EFFORT=none make dev   # с размышлением — в 3–5 раз медленнее
```

**Облако** — OpenAI-compatible API с `json_schema`, `tools` и `max_tokens`; в `.env`:

```bash
TRIAGE_TRIAGER=llm
TRIAGE_LLM_BASE_URL=https://api.openai.com/v1
TRIAGE_LLM_MODEL=<модель>
TRIAGE_LLM_API_KEY=<ключ>
# TRIAGE_LLM_REASONING_EFFORT — убрать, если модель без размышления
```

Живьём проверена только Ollama с `qwen3:8b`, облако — на фейке. Не подойдут
модели, которые не принимают `max_tokens`, — по документации SDK это серия o у OpenAI. Переменные
`OPENAI_CUSTOM_HEADERS`, `OPENAI_ORG_ID` и `OPENAI_PROJECT_ID` сервис с
моделью запускать не дадут.

Модель недоступна или ответила не по схеме — инцидент оценят эвристики, в ответе
`"triager": "heuristic"`. Вызовы модели — в логе, строки `triage.llm`: модель, фаза,
задержка, токены; текста инцидента и ответа там нет.

## База знаний

Документы — `knowledge/<тенант>/*.md`, индексы — в каталоге `TRIAGE_KNOWLEDGE_DIR`, по файлу SQLite на тенанта. Нужна
Ollama с моделью эмбеддингов; адрес — `TRIAGE_EMBEDDING_BASE_URL`, вызов без ключа.

```bash
ollama pull nomic-embed-text
make index              # повторный запуск считает векторы только новых и изменённых чанков
```

Обновляете `nomic-embed-text` — остановите сервис, выполните `ollama pull`, удалите в `TRIAGE_KNOWLEDGE_DIR` файлы
`<тенант>.sqlite` своих тенантов, затем `make index` и запуск. Без удаления прежние векторы останутся в индексе, а вопросы будет
кодировать уже новая модель.

С переменными `OPENAI_*` из раздела «Триаж моделью» индекс тоже не собрать, а сервис с полем `services` в ключах не стартует.

Доступ к базе знаний даёт поле `services` в записи ключа: `{"tenant": "acme", "hash": "…", "services": ["billing", "auth"]}`, все
сервисы тенанта — `["*"]`. Общие документы (`service: shared`) видны любому ключу с этим полем; `make api-key` печатает запись без
него.

Порядок — сначала `make index`, затем поле `services` и перезапуск: без каталога или годного индекса тенанта сервис с таким ключом
не стартует. Дело в самом файле — путь к нему в последних строках ошибки. Модель при старте не нужна.

К API поиск ещё не подключён.

## API

Эндпоинты, DTO и жизненный цикл инцидента — в [спеке ядра](docs/specs/01-core-module.md).

Ключ клиента — в заголовке `Authorization: Bearer`, без верного ключа — `401` ([ADR-0003](docs/adr/0003-api-keys.md)). Открыты `/health` и документация API:
`/docs`, `/docs/oauth2-redirect`, `/redoc`, `/openapi.json`. Ключ принадлежит тенанту: клиент видит и закрывает только
его инциденты, чужой — `404`, как несуществующий; в ответе есть поле `tenant`, в теле запроса оно игнорируется
([спека 05](docs/specs/05-api-keys.md)).

Пример, `TRIAGE_KEY` — ключ, который напечатал `make api-key`:

```bash
curl -X POST localhost:8000/incidents \
  -H "Authorization: Bearer $TRIAGE_KEY" \
  -H 'content-type: application/json' \
  -d '{"title": "Login fails", "description": "401 on token refresh"}'
```

То же с ходом триажа потоком SSE (`-N` — без буфера):

```bash
curl -N -X POST localhost:8000/incidents/stream \
  -H "Authorization: Bearer $TRIAGE_KEY" \
  -H 'content-type: application/json' \
  -d '{"title": "Postgres deadlock", "description": "Orders time out"}'
```

```text
event: tool_start
data: {"tool": "get_service_owner"}

event: tool_result
data: {"tool": "get_service_owner", "ok": true}

event: delta
data: {"text": "Orders"}

event: done
data: {"title": "Postgres deadlock", "status": "triaged", "triage": {...}, ...}
```

- `delta` — части `summary`, черновик. После `fallback` их больше не будет; если модель
  отвечает повторно, они идут с начала без отдельного события. Итог — только `done`;
  поток без `done` — сбой.
- `EventSource` в браузере умеет только `GET`: читать поток через `fetch`.
- События и ошибки — в [спеке 04](docs/specs/04-llm-api-integration.md), раздел 7.1.

## Харнесс и процесс

- Coding-агент: **Claude Code** + `rtk` (см. `AGENTS.md`)
- Работа — **только через Pull Request**, прямых пушей в `main` нет
- Проверочные команды: `make check` перед коммитом, `make check-full` перед PR; CI (GitHub Actions) гоняет `make check-full` на каждый PR и пуш в `main`
