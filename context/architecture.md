# Архитектура

Пишется вручную. `make check` проверяет только ссылки и пути; при смене
слоёв или пути запроса — обновить этот файл. Факты о символах и импортах —
в сгенерированных [modules.md](modules.md) и [dependencies.md](dependencies.md).

## Обзор

Монолит на FastAPI, всё в одном процессе. Слои — подпакеты `triage`;
зависимости идут только вниз, к домену. Решение и отвергнутые
альтернативы — [ADR-0001](../docs/adr/0001-architecture-and-ai-boundary.md),
LLM-адаптер — [ADR-0002](../docs/adr/0002-llm-adapter.md), база знаний —
[ADR-0004](../docs/adr/0004-knowledge-base.md), агент и MCP —
[ADR-0005](../docs/adr/0005-agent-and-mcp.md).

```mermaid
graph TD
    Client["Клиент"] --> Main["Вход: triage.main"]
    Main --> Infra["Инфраструктура: triage.infrastructure"]
    Main --> App["Приложение: triage.application"]
    Infra --> Domain["Домен: triage.domain"]
    App --> Domain
```

| Слой | Модули | Ответственность |
| --- | --- | --- |
| Вход | `src/triage/main.py` | маршруты, запись ключа запроса (`get_api_key`, без ключа — `401`) и его тенант (`get_tenant`), доступ ключа к базе знаний (`get_knowledge_access`), коды ответов (`403`, `404`, `409`, `422` от pydantic через свой обработчик, `503` у базы знаний и расследования); `/mcp` — обычный маршрут, ответ в нём пишет приложение протокола (`McpResponse`); лимит тела `FastAPI(max_body_size=...)` (`413`); сборка приложения (`create_app`, `app_from_env`, `get_service`) |
| Инфраструктура | `src/triage/infrastructure/` | адаптеры портов: `InMemoryIncidentRepository` (`memory.py`), `HeuristicTriager` (`heuristic.py`), `LLMTriager` (`llm/`, OpenAI-compatible SDK — облако или Ollama), `LLMAnswerer` (`llm/answerer.py`, ответ базы знаний с цитатами; `ChatModel` получает готовым, как `LLMTriager`), `ChatAgentModel` (`llm/agent.py`, ход агента), `NomicEmbeddings` (`llm/embeddings.py`, эмбеддинги базы знаний — свой адрес, без ключа); MCP (`mcp/`): сервер с инструментами и ресурсом (`server.py`), HTTP без сессий (`http.py`), клиент в памяти для агента `McpToolExecutorAdapter` (`client_adapter.py`); база знаний (`retrieval/`): чтение и нарезка корпуса, индекс SQLite на тенанта, поиск `SqliteHybridRetriever` (`retriever.py`); поиск записи по API-ключу (`auth.py`); настройки (`config.py`, `TRIAGE_*` из окружения и `.env`) |
| Приложение | `src/triage/application/` | `IncidentService` (`service.py`): сценарии `create`, `create_stream`, `get`, `list`, `search` (похожие по словам), `resolve`, `add_note`; `KnowledgeService` (`knowledge.py`): `ask` — доступ, поиск, ответ модели, повторная проверка цитат; `create_app` собирает его, если хотя бы у одного ключа есть `services`; `AgentRunner` (`agent.py`): цикл агента с пределами и остановкой перед мутацией; `InvestigationService` (`investigation.py`): `investigate`, `latest`, `approve`, последние результаты и ожидающие вызовы — в памяти |
| Домен | `src/triage/domain/` | сущности и DTO (`models.py`), вопрос к базе знаний, найденные чанки, ответ и правило цитат (`knowledge.py`), события хода триажа (`events.py`), инструменты, сообщения и итог агента (`agent.py`), правила переходов и заметок (`lifecycle.py`), правило похожих инцидентов (`similarity.py`), реестр владельцев (`owners.py`), порты (`ports.py`), ошибки (`errors.py`) |

Контракт ядра — [спека](../docs/specs/01-core-module.md).

## Порты и DI

- `Triager` — AI-порт: `stream(incident)` — генератор событий хода триажа, результат
  (`TriageResult`) — его возвращаемое значение: LLM-адаптер отдаёт вызовы инструментов и части `summary`,
  эвристики событий не дают; отказ — `ModelError`,
  сервис переходит на fallback. Адаптеры — эвристики и LLM;
  основной выбирает `TRIAGE_TRIAGER` (`heuristic` по умолчанию), fallback —
  всегда эвристики. LLM-адаптер бросает `LLMUnavailableError` (`ModelError`) на
  любой `openai.APIError`: сеть, таймаут, HTTP-статус — после ретраев SDK, где они положены (`401` — сразу); обрыв или
  событие ошибки посреди стрима — сразу (их SDK не повторяет). После 3 отказов провайдера подряд circuit breaker (`llm/breaker.py`) 30 с
  бросает `LLMUnavailableError("circuit open")` без запроса, затем пропускает одну пробу на окно 30 с. В фазе ответа отказ модели (`refusal`),
  `finish_reason` `length` / `content_filter`, а в любой фазе SSE-кадр, который не декодируется, и кадр валидного JSON чужой формы — `LLMContractError` (`ModelError`)
  без повтора. Перед ответом — фаза инструментов: до трёх запросов с `tools`, без схемы ответа; вызовы исполняются,
  неизвестное имя и неверные аргументы — ошибка для модели, триаж продолжается (спека 04, разделы 4.2–4.3);
  `lookup_recent_incidents` читает прошлые инциденты тенанта из `IncidentRepository` — того же, куда пишет сервис;
  тенант — из текущего инцидента, аргументом, а не в поле адаптера: адаптер один на все запросы;
  текст фазы отбрасывается, отказ провайдера, битый кадр и кадр чужой формы прерывают триаж. Ответ не по схеме — один validation retry, вторая неудача — `LLMContractError("invalid answer")`
  (шаг 4, цикл 4b). Закрытие генератора посреди вызова модели закрывает соединение, пишет `error=cancelled`, серию
  breaker'а не меняет. `openai` импортирует только `triage.infrastructure.llm`
  (контракт `import-linter`).
- `IncidentRepository` — `get` и `list` по тенанту, `save` (вставка или
  замена по тенанту и `id`), без правил жизненного цикла.
- `RetrieverPort` — `retrieve(query)`: до `top_k` чанков тенанта, лучшие первыми; `stats(tenant, services)`: числа документов и чанков
  по сервисам области, `shared` — отдельной строкой. Адаптер `SqliteHybridRetriever`: два
  канала, векторы и слова (FTS5), сливает RRF. Метка файла (тенант, модель, формат) сверяется на каждом запросе и до
  обращения к провайдеру эмбеддингов; оба канала читают одно соединение. При старте `create_app` открывает индексы и сверяет метки
  тенантов, у чьих ключей есть `services`: негоден — сервис не стартует, а испортился после старта — `503` или `500` на запросе (ниже). Индексы собирает
  `make index` (`scripts/build_index`) — отдельный процесс с настройками сервиса.
- `EmbeddingPort` — векторы документов и вопроса; `model` — модель вместе с префиксом документа. Адаптер —
  `NomicEmbeddings`; в тестах — `FakeEmbeddings`.
- `AnswererPort` — `answer(question, chunks)`: ответ с цитатами по найденным чанкам. Адаптер — `LLMAnswerer`; `ChatModel`
  у него с триажем и агентом один на приложение, поэтому и серия отказов breaker'а общая: отказы на инцидентах закрывают чат и вопросам, и наоборот.
- `LLMPort` — `generate(messages, tools)`: следующий ход модели агента, вызовы или готовый ответ. Адаптер `ChatAgentModel` — на один
  запуск, поверх `ChatModel.turn`: законченный ответ без схемы и без повтора. Перед каждым ходом — `admit()`. Обрезанный или пустой ответ и негодные
  аргументы вызова — `LLMContractError`; нет `usage` — верхняя оценка токенов (спека 07, раздел 4).
- `ToolExecutorPort` — `list_tools()`, `execute(name, arguments)`: ошибка, которую модель может исправить, — в результате, недоступный
  источник — `ToolUnavailableError`. Адаптер `McpToolExecutorAdapter` ходит к MCP-серверу в памяти; на каждый запрос — свой клиент и свой цикл
  событий, поэтому звать его можно только из потока без цикла. Мутирующим он считает любой инструмент без явного `readOnlyHint=True` или с `destructiveHint=True`.

Сборка — фабрика `create_app(settings, llm_http_client=None)`: своё
приложение, сервис, репозиторий и ключи на каждый вызов; сервисы инцидентов, базы знаний и расследований, MCP-сервер, ключи — в `app.state`;
`ChatModel` — один, собирается только при `TRIAGER=llm` или ключах с `services`;
MCP-сервер для агента собирается на каждый запуск и одобрение, с доступом ключа; сервер для `/mcp` — один, доступ берёт из запроса, а менеджер
протокола живёт в `lifespan` приложения;
`llm_http_client` — шов для тестов (фейк транспорта `httpx2.MockTransport`). Импорт модулей
окружение не читает: `uvicorn --factory triage.main:app_from_env`
собирает `Settings()` при запуске (`make dev`). Эндпоинты (`APIRouter`)
получают сервис через `Depends(get_service)`. Тесты берут приложение из
`tests/apps.py` — настройки только из явных значений, без `.env` и
`TRIAGE_*` — и подменяют сервис через `app.dependency_overrides`: у
каждого теста свежий сервис с пустым репозиторием. Тесты сервиса
подставляют fake-триажёры из `tests/fakes.py`.

## Жизненный цикл

`new → triaging → triaged → resolved`; `resolved` — терминальный.
Переходы — только функциями `triage.domain.lifecycle` (`start_triage`,
`complete_triage`, `resolve`), общего `set_status` нет. Недопустимый
переход → `InvalidTransitionError`, инцидент не меняется; эндпоинт
`resolve` переводит её в `409`. `IncidentService.resolve` по неизвестному
или чужому `id` → `IncidentNotFoundError`, эндпоинт отдаёт `404`. Переход не мутирует
инцидент — возвращает копию, сервис сохраняет её в репозиторий.
`lifecycle.add_note` добавляет заметку, статуса не меняет: до конца триажа (`triage` пуст) — `InvalidTransitionError`, у закрытого
инцидента — можно. По HTTP отдельного эндпоинта у заметки нет: её пишут одобрение и инструмент MCP.
`complete_triage` сверяет `result.incident_id` с `id` инцидента (LLM05):
расхождение → `TriageMismatchError`, инцидент не меняется.

## Путь запроса `POST /incidents`

1. Встроенный лимит FastAPI: тело больше 128 KiB → `413`, обработчик
   не вызывается.
2. FastAPI разбирает JSON: не вышло — `422`, не UTF-8 — `400`. Затем ключ:
   `get_api_key` не нашёл записи → `401`. Затем тело — как `IncidentIn`;
   ошибка → `422`.
3. `IncidentService.create` создаёт `Incident`: `id`, `created_at` (UTC),
   статус `new`.
4. `lifecycle.start_triage` → `triaging`; сервис сохраняет инцидент.
5. `Triager.stream` до конца: триажёр оценивает категорию, серьёзность и действия;
   ответственного по категории даёт реестр `triage.domain.owners`.
   Триажёр бросил `ModelError` → `WARNING` с классом ошибки, событие
   `Fallback` и результат fallback (`HeuristicTriager`); поток закрыли (клиент ушёл) —
   инцидент завершает fallback; другие исключения — баг:
   `500`, инцидент остаётся в `triaging`.
6. `lifecycle.complete_triage` → `triaged` с `TriageResult`; сервис
   сохраняет инцидент.
7. Ответ — `201 Incident`.

## Путь запроса `POST /incidents/stream`

Шаги 1–6 — те же; ответ — `200 text/event-stream`, события — по мере
триажа: `tool_start`, `tool_result`, `delta`, `fallback`, `done` (спека 04,
раздел 7.1). Поток сервиса (`create_stream`) открывает зависимость
`open_stream`, её выход закрывает генератор. Клиент ушёл → вызов модели
отменяется, инцидент завершает fallback. Всё синхронное: генератор
перебирает и закрывает пул потоков, а не event loop. Баг посреди потока —
ответ без `done`, трассировка в логе сервера.

## Путь запроса `POST /knowledge/ask`

1. Лимит тела, разбор JSON и ключ — как у `POST /incidents`.
2. `get_knowledge_access`: у ключа нет `services` → `403`, до проверки полей.
3. Тело — как `KnowledgeQuestion`; ошибка, в том числе лишнее поле, → `422`.
4. `KnowledgeService.ask`: `service` вне области ключа → тот же `403`, поиска нет.
5. Поиск: метка индекса, эмбеддинг вопроса, два канала. Ничего не нашлось — `200` с
   `insufficient_evidence`, модель не вызывается.
6. Ответ модели с цитатами, их проверка — `200 GroundedAnswer`.

Спросить не удалось (`ModelError`, `KnowledgeUnavailableError`) → `503` и одна запись `WARNING` с классом и
текстом ошибки; эвристического ответа, в отличие от триажа, нет. Breaker открыт — тоже `503`, эмбеддинг запрошен, чат нет. Другие исключения (испорченный индекс,
`UngroundedAnswerError`) — `500`.

## Путь запроса `POST /incidents/{id}/investigate`

1. Ключ, затем `get_knowledge_access`: нет `services` → `403`.
2. `InvestigationService.investigate`: инцидента нет или он чужой → `404`, триаж не закончен → `409`; модель не вызывается.
3. `AgentRunner`: запрос к модели → чтения через MCP → следующий запрос. Останавливают готовый ответ, мутирующий вызов, шесть ответов модели, 20 000
   токенов, третий одинаковый вызов подряд.
4. Ожидающий вызов проверяется до показа: только `add_incident_note` этому инциденту с годным текстом, иначе — `ModelError`.
5. Результат заменяет прежний — по тенанту, области `services` и инциденту; ответ — `200 Investigation`, у `awaiting_approval` — с `approval`.

`ModelError` и `ToolUnavailableError` → `503` и `WARNING`, прежний результат цел. Прочесть его снова — `GET /incidents/{id}/investigation`.

## Путь запроса `POST /approvals/{id}`

Вызов гасится под `Lock`, затем исполняется через такой же MCP-сервер, собранный с доступом ключа: `200 Incident` с заметкой. Нет такого, уже исполнен, заменён или у ключа другая
область → `404`; инструмент отказал → `409`; другой сбой → `500`, и заметка могла записаться. Вызов не возвращается ни в одном случае.

## Путь запроса `POST /mcp`

Ключ (`401`), затем доступ — в `scope` запроса, тело читает приложение протокола. Инструменты — `search_incidents`, `search_knowledge_base`,
`add_incident_note`, ресурс — `kb://stats`. Отказ, который можно исправить, — `isError` с подсказкой; недоступный источник и баг — ошибки протокола с
разными кодами, в логе — только класс. Мутация исполняется сразу, без одобрения.

## Ограничения текущего состояния

- Репозиторий, результаты расследований и ожидающие вызовы — in-memory: данные живут до рестарта процесса, один процесс uvicorn.
- Триаж синхронный внутри запроса; пока он идёт, параллельный `GET /incidents` видит инцидент в `triaging`.
- Баг триажёра (исключение не `ModelError`) или чужой `incident_id`
  оставляют инцидент в `triaging` без пути повторить триаж.
