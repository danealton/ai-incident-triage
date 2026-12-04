# Спека: архитектурные границы и контур безопасности

Статус: согласовано, в работе (`feature/architecture-security`).
Источники: ДЗ №4 (`homework/week-2/04-assignment.md` в репо курса),
сценарий созвона 4, `docs/backlog.md`.

Спека фиксирует план **до кода** (SDD): реализация и тесты обязаны ей
соответствовать, расхождение = баг реализации.

## Назначение

Перед неделей 3 (LLM + RAG) развести код по слоям так, чтобы LLM
подключался через порт и не тянул SDK в домен; сделать границы слоёв
автоматической проверкой; описать угрозы и закрыть первые из них в коде:
лимиты входа (LLM10) и маскирование секретов (LLM02).

## 1. Слои и порты (решение 2026-12-04: полное разделение)

| Слой | Модули | Что внутри | Может импортировать |
| --- | --- | --- | --- |
| Вход | `triage.main` | FastAPI: маршруты, коды ответов, обработчик 422, лимит тела; сборка зависимостей (`get_service`) | все слои ниже |
| Инфраструктура | `triage.infrastructure.{memory,heuristic,config}` | `InMemoryIncidentRepository`, `HeuristicTriager` (правила из `service.py`), `Settings` | приложение, домен |
| Приложение | `triage.application.service` | `IncidentService`: сценарии `create`, `get`, `list`, `resolve` | домен |
| Домен | `triage.domain.{models,lifecycle,ports,errors}` | сущности и DTO (pydantic), правила переходов, порты (`Protocol`), доменные ошибки | только stdlib и `pydantic` |

- **Порты** (`domain/ports.py`):
  - `Triager.triage(incident: Incident) -> TriageResult` — AI-порт;
    `HeuristicTriager` — первый адаптер, LLM-адаптер недели 3 — второй.
  - `IncidentRepository`: `get`, `list`, `save` (вставка или замена по
    `id`) — хранение без правил жизненного цикла; `InMemoryIncidentRepository` — первый
    адаптер, БД — позже.
- **Жизненный цикл** (`domain/lifecycle.py`): чистые функции
  `start_triage(incident)`, `complete_triage(incident, result)` (бывший
  `IncidentStore.save_triage`), `resolve(incident)` — возвращают копию
  или бросают `InvalidTransitionError`. Правила переходов и тексты
  ошибок прежние.
- **Сервис**:
  - `create` — новый `Incident` (`id`, `created_at`) → `start_triage`
    → `save` → `triager.triage` → `complete_triage` → `save`;
  - `get` по неизвестному `id` → `None`, эндпоинт отдаёт `404`, как
    сейчас;
  - `resolve` по неизвестному `id` → `IncidentNotFoundError` (бросает
    сервис, а не репозиторий); эндпоинт отдаёт `404`, на
    `InvalidTransitionError` — `409`, как сейчас.
- **DI**: эндпоинты получают `IncidentService` через
  `Depends(get_service)`; тесты подменяют его сервисом со свежим
  репозиторием.
- **Fake для тестов**: `tests/fakes.py` — `FakeTriager` с заданным
  результатом; тесты сервиса не зависят от эвристик, эвристики
  тестируются через `HeuristicTriager`.

`triage.service`, `triage.store`, `triage.models`, `triage.config`
удаляются. Контракт HTTP не меняется, кроме лимитов из раздела 4.1.
Сбой триажёра между `start_triage` и `complete_triage` (бэклог) здесь
не решается: ADR фиксирует, что его закроет спека недели 3 на уровне
сервиса.

## 2. ADR

`docs/adr/0001-architecture-and-ai-boundary.md`, 30–60 строк: Status
(`Accepted`), Context, Decision (раздел 1), Consequences, Rejected
Alternatives — (1) плоский пакет с запретами только в `AGENTS.md`;
(2) вызов LLM SDK прямо из сервиса без порта; (3) правила жизненного
цикла внутри стора, как в `IncidentStore`.

## 3. Контроль границ

`import-linter` (dev), конфиг в `pyproject.toml`
(`include_external_packages = true`), команда `make boundaries`
(`lint-imports`) — в `make check`. Контракты:

1. `layers` с контейнером `triage`: `main` → `infrastructure` →
   `application` → `domain`; `exhaustive` — новый модуль в `triage`
   обязан попасть в слой.
2. `forbidden`: `triage.domain` и `triage.application` не импортируют
   веб-фреймворк и настройки (`fastapi`, `starlette`,
   `pydantic_settings`, `uvicorn`), LLM SDK (`openai`, `anthropic`,
   `ollama`), HTTP-клиенты (`httpx`, `requests`) и БД (`sqlite3`,
   `sqlalchemy`).

`make typecheck` проверяет и `tests/`: fake-адаптеры сверяются с
портами домена.

Самопроверка для PR — временные нарушения, каждое валит `make check` с
понятным сообщением; вывод — в описание PR: `import fastapi` в домене,
импорт инфраструктуры и `httpx` в приложении, модуль `triage/llm.py` вне
слоёв, `FakeTriager` с сигнатурой не по порту.

## 4. Guardrails

### 4.1. Лимиты входа, LLM10 (решение 2026-12-04)

- `IncidentIn.description`: `max_length=10_000`; `IncidentIn.source`:
  `max_length=100` (сейчас лимита нет у обоих). Превышение → `422`.
- Тело запроса — не больше 128 KiB, проверка до разбора JSON: ASGI-
  middleware `BodySizeLimit` в `main.py` считает байты тела и читает не
  дальше лимита + 1 байт — с `Content-Length` и без него одинаково.
  Превышение → `413` `{"detail": "request body too large"}`, приложение
  не вызывается. Обрыв соединения посреди тела — приложение тоже не
  вызывается.
- Почему 128 KiB: лимит тела не должен отклонять валидный инцидент.
  JSON с `\uXXXX`-экранированием тратит на символ вне BMP 12 байт
  (суррогатная пара), и валидный инцидент весит до
  (200 + 10 000 + 100) × 12 байт ≈ 121 KiB.
- **Негативные тесты**: `description` в 10 001 символ и `source` в 101
  символ → `422`; тело больше лимита с `Content-Length` и без него
  (chunked) → `413`, инцидент не создан. Граничные: `description` в
  10 000 символов и `source` в 100 → `201`.
- **Оракул свойства 1** (property-тест из ДЗ №3) меняется вместе с
  лимитами: тело больше 128 KiB → `413`; иначе `201` по правилам
  `IncidentIn` с новыми лимитами; иначе `422`; никогда `5xx`. Длины у
  лимитов в генераторе дополняются значениями 9 999, 10 000, 10 001.

### 4.2. Секреты в конфиге, LLM02

- `Settings`: поле `llm_api_key: SecretStr | None = None` с
  `min_length=20` (под неделю 3); `hide_input_in_errors=True`.
- `.env.example`: `TRIAGE_LLM_API_KEY=` с пустым значением.
- **Негативные тесты**: ключ короче 20 символов → `ValidationError`, в
  тексте которой нет значения ключа; `repr` и `str` настроек и
  строковое представление `model_dump()` не содержат ключ.
- Красный коммит: поле есть, `hide_input_in_errors` нет — тест текста
  ошибки падает (проверено 2026-12-04: без настройки ключ попадает в
  текст `ValidationError`).

### 4.3. Контракт API и фаззинг (решение 2026-12-04)

- Все коды ответов описаны в OpenAPI (`responses=` в эндпоинтах):
  `POST /incidents` — `400`, `413`, `422`; `GET /incidents/{id}` —
  `404`; `resolve` — `404`, `409`. Тело ошибок `HTTPException` —
  модель `ErrorMessage` (`{"detail": "..."}`).
- `tests/test_api_contract.py` — точный набор кодов каждого эндпоинта в
  схеме, включая недостижимые для фаззера без состояния `409` и `413`.
- `tests/test_api_fuzz.py` — Schemathesis (dev, `4.34.4`): все
  эндпоинты по схеме из приложения, профиль `gate`; проверки — нет
  `5xx`, ответ по схеме, код описан. Проверка `Allow` на `405` выключена
  (поведение Starlette, бэклог). Вне прогона мутантов: медленный, а под
  fork mutmut Schemathesis завершается с кодом 35.

**Запрещено (defensive masking):** перехват `ValidationError` с заменой
текста; лимиты через обрезку входа; `except Exception` в middleware.

## 5. Модель угроз

`docs/security/threat-model.md`, 15–30 строк:

- 4 угрозы OWASP Top 10 for LLM Applications (2025): LLM01 Prompt
  Injection через текст инцидента; LLM02 Sensitive Information
  Disclosure — секреты и данные инцидентов; LLM05 Improper Output
  Handling — ответ модели в `TriageResult`; LLM10 Unbounded
  Consumption. Для каждой — чем закрыта сейчас или на какой неделе.
- Границы доверия: клиент → HTTP, сервис → LLM-провайдер, репозиторий.
- Lethal Trifecta: разорвана вершина внешней коммуникации — у модели
  нет инструментов и своих каналов наружу, её ответ — только
  `TriageResult` с проверкой схемы.

## 6. SAST и сканеры (решение 2026-12-04)

- `ruff`: правила `S` (bandit) в `make lint`; в тестах (`tests/`,
  `scripts/**/test_*.py`) исключение только для `S101` (`assert`).
- `pip-audit` (dev) по зависимостям из `uv.lock` — `make audit`, в
  `make check-full` и CI: ходит в сеть, поэтому не на коммит.
- `gitleaks` (Homebrew, установка — с согласия):
  - хук `commit-msg` — проверка staged-изменений; без установленного
    `gitleaks` хук падает с подсказкой `brew install gitleaks`;
  - `make secrets` — проверка всей истории, в `make check-full`;
  - CI — шаг через action, закреплённый по SHA, как `setup-uv`;
  - разовый прогон по истории обоих репозиториев (проекта и курса) —
    результат в описании PR.

## 7. AGENTS.md и агент

- Команда проверки: что входит в `make check` и `make check-full`
  (тесты, границы, SAST, аудит зависимостей, скан секретов).
- Ссылки на `docs/adr/` и `docs/security/threat-model.md`.
- Запреты:
  - ставить пакеты без проверки (slopsquatting): имя, автор, возраст,
    загрузки — и согласие человека;
  - читать и коммитить `.env`, хардкодить секреты;
  - `shell=True`, `eval`/`exec`, `pickle`, `yaml.load` без `SafeLoader`;
  - подавлять находки безопасности (`# noqa: S…`, `# nosec`) без
    пояснения в той же строке.
- `.claude/settings.json` проекта: `deny` на чтение `.env` и `.env.*`.
- `context/architecture.md` и `context/conventions.md` — под новые
  слои; `make docs`.

## Шаги реализации

1. Слои и порты: перенос модулей, `IncidentService`, репозиторий,
   `HeuristicTriager`, `FakeTriager`; тесты переезжают на швы сервиса и
   HTTP, поведение не меняется. Пути в mutmut и cosmic-ray, `context/`,
   `AGENTS.md`.
2. `import-linter` и контракты в `make check`; самопроверка.
3. ADR.
4. Лимиты входа: красный → зелёный; оракул свойства 1.
5. Секреты в конфиге: красный → зелёный; `.env.example`.
6. Модель угроз; `ruff S`, `pip-audit`, `gitleaks`, CI.
7. `AGENTS.md`, `.claude/settings.json`, `make check-full`, PR.

## Negative Constraints

- Новые зависимости — только `import-linter` и `pip-audit` (dev);
  `gitleaks` — системный, через Homebrew.
- Без LLM SDK и LLM-адаптера — это неделя 3.
- Без БД: репозиторий остаётся in-memory.
- Контракт HTTP — прежний, кроме лимитов из раздела 4.1.
- Без тестов приватных функций и моков внутренностей; fake — только
  реализация порта.

## Допущения и ограничения

- `triage.main` остаётся точкой входа (`uvicorn triage.main:app`) и
  стоит выше инфраструктуры: HTTP-слой и сборка зависимостей вместе,
  пока HTTP-адаптер один.
- Pydantic в домене допустим: модели — контракт данных, а не
  инфраструктура.
- Генератор `context/` пока не проверялся на подпакетах; если он их не
  видит — правка генератора входит в шаг 1.
- Сдача — PR `feature/architecture-security` → `main`; первые коммиты
  ветки — бэклог по ревью PR #5 и статус спеки ДЗ №3.

## Изменения по ходу реализации

- 2026-12-04. Шаг 1 сделан как рефакторинг, а не по TDD: код раньше
  тестов. Защитой были HTTP- и property-тесты, у которых сменилась только
  фикстура; тесты новых швов (`lifecycle`, `IncidentService`, fake-
  триажёры) написаны после кода. Их силу подтверждает мутационный гейт
  (0 выживших), но не порядок работы. Дальше каждый шаг — с красного
  коммита.
- 2026-12-04. `IncidentRepository` без `add`: в `create` за ним сразу шёл
  `save` того же инцидента, и мутант «`add` ничего не делает» выживал.
  Остался один `save` — вставка или замена по `id`.
- 2026-12-04. `create` сохраняет инцидент после каждого перехода, как
  прежний стор: при сбое триажёра инцидент остаётся в `triaging`. Тест с
  `FailingTriager` фиксирует это поведение (пробел из бэклога) — без него
  сохранение `triaging` ничем не проверялось.
- 2026-12-04. Генератор `context/` не связывал `from пакет import модуль`
  с подмодулем: у `triage.domain.lifecycle` не было ни потребителей, ни
  тестов. Исправлено, тест в `scripts/context_gen/test_extract.py`.
- 2026-12-04. Контроль границ усилен после ревью подключения: контракт
  слоёв — `exhaustive` (модуль вне слоёв обходил контракт), в запрете —
  LLM SDK, HTTP-клиенты и БД (главный риск ADR), `mypy` — и по `tests/`
  (fake-адаптеры могли разойтись с портами).
- 2026-12-04. `BodySizeLimit` без отдельной проверки `Content-Length`:
  отказ по заголовку и по подсчёту байт дают один ответ, тест их не
  различит — мутант без проверки заголовка выжил бы. Память ограничена
  лимитом в обоих вариантах; заголовок сберёг бы только трафик. От
  медленной отправки тела (slowloris) не защищает ни один вариант — это
  таймауты сервера, в модель угроз.
- 2026-12-04. Мутанты `BodySizeLimit` нашли пробел: при обрыве
  соединения посреди тела приложение получало обрезанное тело. Теперь
  не вызывается (тест — красный до правки). Сравнения строк типов ASGI
  (`<`, `>`, `is`) — эквивалентные мутанты, `# pragma: no mutate`;
  пропуск `lifespan` закреплён отдельным тестом.
- 2026-12-04. Фаззинг Schemathesis — добавлен по ходу шага 4 (раздел
  4.3). Версия `4.34.4`, а не свежая `4.35.0`: релиз вышел в день
  установки. Фаззер нашёл неописанные `404` и `400` (тело, которое FastAPI
  не может декодировать, — `400`, а не `422`) и неполный `Allow` у `405`.
  `make check-full`: ~1,5 → ~4,5 мин — cosmic-ray мутирует коды в
  `responses=`, их убивает тест схемы.
