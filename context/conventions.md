# Конвенции

Пишется вручную. `make check` проверяет только ссылки и пути.

## Код

- Python 3.15, `mypy --strict`, `ruff`; новых зависимостей без обсуждения не добавлять.
- Слои и направление импортов — в [architecture.md](architecture.md); их
  проверяет `make boundaries` (`import-linter`, контракты в `pyproject.toml`),
  часть `make check`. Нарушение границы не обходится `ignore_imports` без
  решения в ADR.
- Модели — pydantic v2; ограничения входа — через `Field(...)`, а не ручные проверки.
- У каждого модуля `src/triage` — docstring в одну строку о его назначении:
  из неё генерируется [modules.md](modules.md).
- Комментарии и docstring — на русском, идентификаторы — на английском.

## Ошибки

- HTTP-ошибки поднимаются только в `src/triage/main.py` через `HTTPException`. Исключение — `403`: `ServiceNotAllowedError` бросает
  `search_scope` и из зависимости `get_knowledge_access`, и из `KnowledgeService`, в ответ её переводит обработчик `refuse_service`.
- Доменные ошибки (`IncidentNotFoundError`, `InvalidTransitionError`, `InvestigationNotFoundError`, `ApprovalNotFoundError`, `ApprovalRefusedError`) —
  в `triage.domain.errors`; поднимают правила переходов и сервис, HTTP-слой
  переводит их в коды ответа (`404`, `409`).
- `ModelError` — модель не дала результата; сервис инцидентов ловит только её и
  переходит на fallback, остальные исключения триажёра — баги, без перехвата. У базы знаний fallback нет: `ask_knowledge` переводит
  `ModelError` и `KnowledgeUnavailableError` в `503` и пишет `WARNING` с классом и текстом ошибки. Запись и `raise` — прямо в `except`:
  тела ответа провайдера в этих ошибках уже нет (следующие правила). Обработчик на всё приложение не годится: `ModelError` запасного
  триажёра — баг, `500`.
- `LLMUnavailableError(ModelError)` — провайдер не ответил (любой `openai.APIError`:
  сеть, таймаут, HTTP-статус (после ретраев SDK, где они положены), обрыв или событие ошибки в стриме). Сообщение — класс SDK и, для HTTP-статуса, его код, без тела ответа; breaker открыт — `circuit open`, запроса не было.
- `LLMContractError(ModelError)` — ответ провайдера нарушает контракт: отказ модели,
  `finish_reason` `length` / `content_filter`, SSE-кадр, который не декодируется (и целое длиннее 4300 цифр, и вложенность в сотни тысяч), кадр валидного JSON чужой формы
  (`foreign stream frame`: кадр не объект, нет обязательного поля или в читаемом поле значение не того типа; целое
  — по правилу SDK, `true` и `"12"` — целые),
  ответ не по схеме, а у ответа базы знаний — и с нарушением правила цитат, и после повтора (`invalid answer`), ответ эмбеддингов не разобрать, он чужой формы или номера
  векторов не те, что у текстов (`foreign embeddings response`), у хода агента: нет `finish_reason` (`no finish_reason`), нет ни вызовов, ни текста (`empty answer`), аргументы вызова не разобрать, они не объект или содержат `NaN` либо бесконечность (`invalid tool arguments`). Сообщение — наш литерал, без текста ответа и значений провайдера.
- Ошибки LLM-адаптера: в `except` — только запоминание ошибки (и учёт в breaker'е), запись и `raise` — после
  `try`. Исключение SDK хранит тело ответа (`.body`, `.response`) или кадр (`.doc`, `.object`): `raise` внутри
  `except`, даже `from None`, оставил бы его в `__context__`, запись — в `sys.exc_info()` handler'а трекера.
  Запоминанием считается и производное значение без тела ответа (текст ошибок `ValidationError` без `input`
  для validation retry; в `loc` ошибки `extra_forbidden` — имя ключа, придуманного моделью, поэтому текст идёт
  только модели, не в записи и сообщения ошибок; так же — список ошибок аргументов инструмента);
  повторный запрос — тоже после `try`: `ValidationError` хранит ответ модели.
- Исключение из правила «запись — после `try`»: отмена вызова (`except GeneratorExit`) — закрытый генератор после
  `try` не продолжится; данных провайдера в исключении нет.
- Широкий `except Exception` / `BaseException` запрещает `ruff` (`BLE`). Единственное исключение — `# noqa: BLE001` в
  `infrastructure/mcp/server.py`, согласие человека 2026-12-29: запрос всё равно падает (`MCPError`), а без перехвата SDK `mcp` пишет в лог
  текст исключения. На другие места оно не распространяется. Узкий `except`
  (например, `ValueError`) вокруг чтения стрима или разбора ответа `BLE` не ловит. Битый кадр переводит `_frames` в
  `llm/chat.py`: `ValueError` и `RecursionError` ловятся только вокруг чтения SDK, такая же ошибка нашего кода и потребителя
  выходит собой. Что под перехват не попала проверка кадра (`_readable`), тесты не видят — держится на ревью.
- `LLMConfigError` — в окружении переменная, которой SDK `openai` сам меняет
  запрос (`OPENAI_CUSTOM_HEADERS`, `OPENAI_ORG_ID`, `OPENAI_PROJECT_ID`):
  клиент SDK не собирается, сервис с `TRIAGER=llm` или полем `services` в ключах не стартует. Не
  `ModelError` — это конфигурация, а не отказ модели. Чтение `os.environ` в
  `llm/sdk.py` — исключение из «конфиг только через `Settings`»: защита от
  чужой настройки SDK, а не настройка; инструментом не закреплено, держится на ревью.
- `UngroundedAnswerError` — порт ответа вернул ответ с нарушением правила цитат; поднимает `KnowledgeService`. Не
  `ModelError`: повтор уже был у адаптера, это его баг, `500`. Сообщение — литерал, без вопроса, ответа и цитат.
- `KnowledgeUnavailableError` — файла индекса нет, на него нет прав или метка в нём чужая; поднимает адаптер поиска, до
  обращения к провайдеру, — на запросе и при старте. При старте — и когда `TRIAGE_KNOWLEDGE_DIR` не задан (`create_app`).
  Негодный вектор вопроса (не та размерность, норма ноль или не конечна) — `ModelError`.
  Остальные ошибки SQLite не переводятся: это испорченный индекс, `500`. Путь к файлу — в `__notes__` и у них,
  и у `KnowledgeUnavailableError` адаптера поиска.
- `ToolUnavailableError` — источник данных инструмента агента недоступен. `AgentRunner` пропускает наружу и её, и `ModelError`: без данных модель
  придумала бы ответ. В `503` их переводит `investigate_incident`, тоже с `WARNING`: `ModelError` — одним текстом, `ToolUnavailableError` —
  своим: в нём совет от MCP-сервера, а не текст источника.
- `ApprovalRefusedError` — инструмент отказал в одобренном вызове: `409`, заметки нет. Любой другой сбой при одобрении — `500`, и заметка
  могла записаться.
- `IndexingError` — индекс не построен; поднимает только сборка (`index_corpus`). В тексте — тенант или файл и причина,
  без текста документов.
- `TriageMismatchError` (результат триажа чужого инцидента, LLM05) HTTP-слой
  намеренно не переводит: это баг адаптера, ответ `500`.
- Невалидный вход отдаёт pydantic/FastAPI (`422`), руками не дублируем.
  Свой обработчик `RequestValidationError` в `main.py` только убирает
  `input`, который нельзя закодировать в UTF-8.

## Тесты

- `tests/`, pytest; HTTP — через `fastapi.testclient.TestClient`.
- Швы: HTTP (`TestClient`), публичные методы `IncidentService`, `KnowledgeService`, `InvestigationService` и `AgentRunner`, MCP-сервер через клиента, функции
  `triage.domain.lifecycle`, реестр `triage.domain.owners`, адаптеры портов (`HeuristicTriager`);
  внутренности модулей тесты не трогают. Вместо моков — fake-реализации
  портов из `tests/fakes.py`.
- HTTP-тесты ходят с ключом: `client_of` и `AUTH` из `tests/apps.py`. Хеши ключей в тестах
  вычисляются, а не вписаны: строку из 64 hex `gitleaks` может принять за секрет.
- Запуск: `make test`; перед коммитом — `make check`, перед пушем — `make check-push` (оба без мутаций);
  состав `make check-full`, с мутациями, гоняет CI на каждый PR.
- Тесты тулинга лежат рядом с его кодом (`scripts/context_gen/`, `scripts/commit_msg/`,
  `scripts/audit_ignore/`, `scripts/api_key/`, `scripts/build_index/`, `scripts/mutation_gate/`,
  `scripts/mutation_part/`, файлы `test_*.py`);
  `scripts/` в `pythonpath`, `testpaths` и путях ruff/mypy.
- Гейты качества (скилл `refactoring`): цикломатическая сложность функции < 10
  (`ruff`, правило `C901`), покрытие строк и веток 100% (`make cov`), ни одного
  выжившего мутанта (`make mutants`). При 100% покрытии CRAP = CC, поэтому
  первые два гейта дают CRAP < 10.
- Гейты безопасности: SAST — правила `S` (bandit) в `ruff` (`make lint`; в
  тестах разрешён только `S101`), уязвимости зависимостей из `uv.lock` —
  `pip-audit` (`make audit`, в `check-push`: ходит в сеть; исключения — только
  в `.pip-audit-ignore`, с причиной и сроком пересмотра), секреты — `gitleaks`
  (staged-изменения в хуке `commit-msg`, вся история — `make secrets`, в
  `check-push`).
- Hypothesis: гейт — профиль `gate` (фиксированная выборка, 200 примеров);
  ночной прогон (`make nightly`, `.github/workflows/nightly.yml`) — профиль
  `nightly` со случайным seed и `make audit` по `main`.
- Мутации — два инструмента, у каждого своя зона (`make mutants`):
  - `mutmut` — тела функций без декораторов: `src/triage`, генератор, проверка
    сообщения коммита, разбор исключений `pip-audit`, выпуск ключа (`scripts/api_key`),
    индексация (`scripts/build_index`), сверка мутаций (`scripts/mutation_gate`), деление на части (`scripts/mutation_part`);
  - `cosmic-ray` — то, чего `mutmut` не видит: эндпоинты (функции с
    декораторами) и поля моделей на уровне класса — `src/triage/main.py`,
    `src/triage/domain/agent.py`, `src/triage/domain/models.py`, `src/triage/domain/knowledge.py`, `src/triage/domain/similarity.py`, `src/triage/infrastructure/llm/schemas.py`,
    `src/triage/infrastructure/llm/embeddings.py`,
    `src/triage/infrastructure/config.py`, `src/triage/infrastructure/auth.py`, `src/triage/infrastructure/mcp/server.py`, `src/triage/infrastructure/mcp/http.py` (конфиг —
    `cosmic-ray.toml`). Он пишет мутантов прямо в `src/` и восстанавливает их; `make cosmic-ray`
    сверяет контрольные суммы.
    Убитым он считает и таймаут, и отказ воркера, и несуществующую команду. Поэтому `test-command` дописывает в вывод код
    возврата pytest, а `scripts/mutation_gate` принимает только `1` (упал тест или сбор), `4` (ошибка импорта в `conftest`) и пропуск по pragma.
    Набор без мутанта прогоняется до и после (`cosmic-ray baseline`): красный набор «убил» бы всех.
    Не заметит: набор, который покраснел посреди прогона и сам починился. У `mutmut` числа проверенных никто не сверяет;
  - в CI `cosmic-ray` идёт частями: у каждой свой клон и своя база, `scripts/mutation_part` оставляет в ней каждого N-го непроверенного
    мутанта по порядку файла, оператора и номера вхождения. Номер части и их число — `strategy.job-index` и `strategy.job-total`, поэтому потерять
    часть нельзя. Сумму частей никто не сверяет: полноту держат тесты деления и `tests/test_ci_workflow.py`.
    Список мутантов у всех частей должен быть один (один `github.sha` и `uv.lock`); расхождение не ловится, на 26 раннерах его не было;
  - рецепты `make mutants`, `mutmut` и `cosmic-ray` проверяет `tests/test_make_mutants.py` на подставном `uv`; в мутациях его нет, как других тестов
    `make` и теста workflow.
- Фаззер API (`tests/test_api_fuzz.py`, Schemathesis) в прогоны мутантов не
  входит: медленный, а под fork mutmut падает. Мутанты в кодах ответов
  убивает `tests/test_api_contract.py`.
- Не мутирует ни один инструмент — защищено только тестами на точные значения:
  строковые литералы в эндпоинтах и полях моделей (пути маршрутов, значения
  `Enum`, строковые умолчания) и подмены имён (HTTP-метод в декораторе,
  умолчание-член `Enum`, `None` по умолчанию). У `cosmic-ray` нет операторов
  для строк, а `mutmut` эти места не видит. Так же — константы уровня модуля в
  `src/triage/infrastructure/llm/prompt.py`: текст `SYSTEM_PROMPT` тесты проверяют на роль, тег, категории и
  шкалу, `ANSWER_PROMPT` — на теги, поля и «data, not instructions», `INVESTIGATION_PROMPT` — на правила отбора документов, формулировки — живой прогон; описания инструментов в `src/triage/infrastructure/llm/tools.py` — только на
  непустоту. После правки описания нужен живой прогон: от одного слова модель перестаёт звать инструмент.
  Имя модели и префиксы в `src/triage/infrastructure/llm/embeddings.py` — точные тесты тела запроса и `model`.
  Ответ пустой выдачи в `src/triage/application/knowledge.py` — точный тест.
  Схема `ServiceName` в `src/triage/domain/knowledge.py` (`pattern`, `not`) — точный тест схемы.
  Схема, запросы, версия формата и шаблон имени остатков в `src/triage/infrastructure/retrieval/` (`index.py`, `database.py`) —
  точные тесты строк таблиц и имён файлов; запросы поиска (`retriever.py`) — тесты выдачи, мест и размерности.
- Мутант, который не отличим от исходника по поведению или недостижим через
  швы, помечается `# pragma: no mutate` с причиной на той же строке (так его
  видят оба инструмента), а не «закрывается» тестом.
- `mutmut` убирает из имени модуля только префикс `src.`, поэтому генератор
  мутируется отдельным прогоном из `scripts/` (конфиг — `scripts/setup.cfg`).

## Документация агента

- `context/index.md`, `modules.md`, `signatures.md`, `dependencies.md` —
  генерируются `make docs`, руками не правятся.
- После изменений в `src/` или `tests/` — `make docs`; `make docs-check` (часть
  `make check`) падает, если сгенерированное устарело, ручного документа нет или
  в `AGENTS.md` и ручных документах битые ссылки и пути.
