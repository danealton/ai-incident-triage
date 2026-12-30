# AI Incident & Bug Triage

Сквозной проект курса **Edge of Tomorrow** (трек 1 — SaaS Backend), недели 1–5.
Ментор — [@larchanka](https://github.com/larchanka). Ревью идёт по спецификациям, код не показываем.

Сервис принимает багрепорты/алерты, сопоставляет их с логами, документацией
и кодовой базой и предлагает первичное решение, теги и ответственного инженера.
Сейчас: HTTP API, in-memory хранилище, триаж моделью (облако или Ollama) с
fallback на правиловые эвристики, база знаний — ответы по runbook'ам и разборам
инцидентов с цитатами, агент расследования, который предлагает план и ждёт одобрения человека, и MCP-сервер с теми же
инструментами. Триаж базой знаний пока не пользуется.

## Дорожная карта

- **Неделя 1 (Done):** HTTP API каркас, базовые модели, in-memory store, эвристический триаж, `make check`
- **Неделя 2 (Done):** TDD и устойчивое ядро: статусы жизненного цикла инцидента, сохранение результата триажа, изоляция стора через DI; хранилище in-memory, БД (SQLite/SQLModel) отложена — DI позволит заменить стор без правок эндпоинтов
- **Неделя 3 (Done):** Интеграция LLM: ответ по JSON Schema, read-only инструменты, поток SSE, fallback на эвристики — [ADR-0002](docs/adr/0002-llm-adapter.md); база знаний: гибридный поиск (FTS5 и векторы) и ответ с проверенными цитатами — [ADR-0004](docs/adr/0004-knowledge-base.md)
- **Неделя 4:** Агент расследования с одобрением человека и свой MCP-сервер — [ADR-0005](docs/adr/0005-agent-and-mcp.md) (готово). Поиск по базе знаний в триаже — в [бэклоге](docs/backlog.md); интеграций с GitHub, Slack и Jira нет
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
make check-push         # + аудит зависимостей и секреты в истории — перед пушем, его зовёт хук pre-push
make check-full         # + мутации (mutmut, cosmic-ray), около часа; CI гоняет то же на каждый PR, но параллельно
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

После обновления сервиса, которое сменило формат индекса или модель эмбеддингов: остановить сервис, `make index`, запустить. Прежний
процесс на новом индексе отвечает `503`.

Обновляете `nomic-embed-text` — остановите сервис, выполните `ollama pull`, удалите в `TRIAGE_KNOWLEDGE_DIR` файлы
`<тенант>.sqlite` своих тенантов, затем `make index` и запуск. Без удаления прежние векторы останутся в индексе, а вопросы будет
кодировать уже новая модель.

С переменными `OPENAI_*` из раздела «Триаж моделью» индекс тоже не собрать, а сервис с полем `services` в ключах не стартует.

Доступ к базе знаний даёт поле `services` в записи ключа: `{"tenant": "acme", "hash": "…", "services": ["billing", "auth"]}`, все
сервисы тенанта — `["*"]`. Общие документы (`service: shared`) видны любому ключу с этим полем; `make api-key` печатает запись без
него.

Порядок — сначала `make index`, затем поле `services` и перезапуск: без каталога или годного индекса тенанта сервис с таким ключом
не стартует. Дело в самом файле — путь к нему в последних строках ошибки. Модель при старте не нужна.

Вопрос — на английском, `TRIAGE_KEY` — ключ, у которого есть `services`. Отвечает модель чата (`TRIAGE_LLM_*`) при любом
`TRIAGE_TRIAGER`:

```bash
curl -X POST localhost:8000/knowledge/ask \
  -H "Authorization: Bearer $TRIAGE_KEY" \
  -H 'content-type: application/json' \
  -d '{"question": "What does ERR_POOL_429 mean and how do I recover?"}'
```

```json
{"answer": "ERR_POOL_429 means there are no free connections in the checkout connection pool…",
 "citations": [{"chunk_id": "checkout-connection-pool#release-leaked-connections",
                "quote": "Terminate checkout sessions that stay idle in transaction for more than five minutes:"}],
 "insufficient_evidence": false}
```

- `service` и `doc_type` (`runbook` или `incident`) необязательны и только сужают поиск; лишнее поле — `422`.
- Цитата — дословный текст найденного фрагмента, это проверяет код. Что она подтверждает ответ, код не проверяет: команды сверяйте с документом.
- `insufficient_evidence: true` — в найденных фрагментах ответа нет, так решила модель (или не нашлось ни одного фрагмента). Ищется только
  в документах, открытых ключу. `503` — спросить не удалось: недоступны модель, эмбеддинги или индекс либо их ответ негоден, в том
  числе обрезан по `TRIAGE_LLM_MAX_TOKENS`; причина — в логе.
- `403` — у ключа нет базы знаний или `service` ему не открыт.
- На `qwen3:8b` ответ занимает обычно 5–20 с, с повтором — до 35 с. Подробнее — в [спеке 06](docs/specs/06-hybrid-rag.md), раздел 6.

## Расследование инцидента

Агент ищет похожие инциденты и документы базы знаний, составляет план и останавливается: в инцидент план попадёт только после
одобрения. Нужны ключ с `services`, индекс (раздел «База знаний») и модель чата — при любом `TRIAGE_TRIAGER`. Триаж инцидента должен
быть закончен.

```bash
curl -X POST localhost:8000/incidents/$INCIDENT_ID/investigate -H "Authorization: Bearer $TRIAGE_KEY"
```

```json
{"stop_reason": "awaiting_approval", "answer": null, "step_count": 2, "total_tokens": 2321,
 "tool_calls": [{"name": "search_incidents", "arguments": {"query": "Checkout requests time out", "limit": 5}, "ok": true},
                {"name": "search_knowledge_base", "arguments": {"query": "ERR_POOL_429", "doc_type": "runbook", "limit": 5}, "ok": true}],
 "approval": {"id": "ad795d3b…", "tool": "add_incident_note",
              "arguments": {"incident_id": "60f21d92…", "note": "Title: Checkout connection pool exhausted…"}}}
```

Прочитать `approval.arguments.note` целиком и сверить с документами: источники и команды в нём написала модель, код их не
проверяет. Согласны — одобрить, `APPROVAL_ID` — `approval.id`; нет — ничего не делать.

```bash
curl -X POST localhost:8000/approvals/$APPROVAL_ID -H "Authorization: Bearer $TRIAGE_KEY"
```

Ответ — инцидент, план в нём — последняя запись в `notes`.

- `completed` — плана нет, объяснение в `answer`, обычно «подходящих документов не нашлось». Это вывод
  модели, runbook может и существовать: проверьте запросы в `tool_calls`. `max_steps_reached`, `budget_exceeded`,
  `loop_detected` — агент остановлен пределом: запустить ещё раз или разбираться самому.
- Ответ потерян — `GET /incidents/{id}/investigation` вернёт последний законченный результат.
- Одобрение одноразовое. Новый законченный запуск с той же областью `services` его отменяет, прерванный ошибкой — нет. `404` на одобрение — уже использовано, заменено или создано ключом с другими
  `services`; `409` — заметка не записана, нужен новый запуск; `500` — сначала посмотреть `notes`: заметка могла записаться.
- `503` — модель, эмбеддинги или индекс недоступны либо ответ модели негоден, в том числе обрезан по `TRIAGE_LLM_MAX_TOKENS`; `403` — у
  ключа нет базы знаний; `409` на запуск — триаж не закончен.
- На `qwen3:8b` запуск занимает 8–27 с без размышления и 31–74 с с ним. Перезапуск сервиса теряет результаты вместе с инцидентами.

## MCP

Те же инструменты — для внешнего клиента: `POST /mcp`, Streamable HTTP без сессий, ключ — в `Authorization`, как у остальных
эндпоинтов. Например, Claude Code:

```bash
claude mcp add --transport http triage http://localhost:8000/mcp --header "Authorization: Bearer $TRIAGE_KEY"
```

Клиент сохранит ключ у себя в настройках открытым текстом.

| Имя | Что делает |
| --- | --- |
| `search_incidents` | похожие инциденты тенанта по словам заголовка и описания |
| `search_knowledge_base` | фрагменты документов, открытых ключу; без `services` у ключа — отказ |
| `add_incident_note` | заметка в инциденте; меняет данные |
| `kb://stats` | ресурс: число документов и фрагментов по сервисам, открытым ключу; без `services` — отказ |

**`add_incident_note` исполняется сразу**, без одобрения на сервере: инструмент помечен `destructiveHint`, спрашивать человека — дело
клиента. Не разрешайте его в клиенте автоматически.

Проверить без клиента:

```bash
curl -X POST localhost:8000/mcp \
  -H "Authorization: Bearer $TRIAGE_KEY" \
  -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}'
```

## API

Эндпоинты, DTO и жизненный цикл инцидента — в [спеке ядра](docs/specs/01-core-module.md); заметки, расследование, одобрение и `/mcp` — в
[спеке 07](docs/specs/07-agents-and-mcp.md).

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
- Проверочные команды: `make check` перед коммитом, `make check-push` перед пушем; CI (GitHub Actions) гоняет состав `make check-full` параллельными заданиями на каждый PR — без зелёного `check` PR не слить — и `make check-push` на пуш в `main`
