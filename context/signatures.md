# Сигнатуры

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

## `triage` — [src/triage/__init__.py](../src/triage/__init__.py)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `main` | `main() -> None` | — | L4 |

## `triage.application` — [src/triage/application/__init__.py](../src/triage/application/__init__.py)

## `triage.application.agent` — [src/triage/application/agent.py](../src/triage/application/agent.py)

### Классы

- **`class AgentRunner`** (L20) — Ведёт запуск агента через порты модели и инструментов.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `AgentRunner.__init__` | `__init__(self, llm: LLMPort, tools: ToolExecutorPort, max_steps: int=6, max_total_tokens: int=20000) -> None` | — | L26 |
| `AgentRunner.run` | `run(self, instructions: str, goal: str) -> AgentResult` | — | L34 |

## `triage.application.investigation` — [src/triage/application/investigation.py](../src/triage/application/investigation.py)

### Объекты модуля

- `logger = logging.getLogger(__name__)`
- `NOTE_TOOL = 'add_incident_note'`

### Классы

- **`class InvestigationService`** (L45) — Запускает агента и хранит последний результат инцидента, в памяти.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `InvestigationService.__init__` | `__init__(self, incidents: IncidentService, model_of: Callable[[str], LLMPort], tools_of: Callable[[Tenant, ServiceScope \| None], ToolExecutorPort], instructions: str, task_of: Callable[[Incident], str]) -> None` | — | L52 |
| `InvestigationService.investigate` | `investigate(self, tenant: Tenant, services: ServiceScope, incident_id: str) -> Investigation` | — | L70 |
| `InvestigationService.latest` | `latest(self, tenant: Tenant, services: ServiceScope \| None, incident_id: str) -> Investigation` | — | L95 |
| `InvestigationService.approve` | `approve(self, tenant: Tenant, services: ServiceScope \| None, approval_id: str) -> Incident` | — | L101 |

## `triage.application.knowledge` — [src/triage/application/knowledge.py](../src/triage/application/knowledge.py)

### Объекты модуля

- `NOTHING_FOUND = 'No documents match the question.'`

### Классы

- **`class KnowledgeService`** (L19) — Отвечает на вопрос по документам тенанта из области ключа.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `KnowledgeService.__init__` | `__init__(self, retriever: RetrieverPort, answerer: AnswererPort) -> None` | — | L22 |
| `KnowledgeService.ask` | `ask(self, tenant: Tenant, allowed: ServiceScope \| None, question: str, service: str \| None=None, doc_type: DocType \| None=None) -> GroundedAnswer` | — | L26 |

## `triage.application.service` — [src/triage/application/service.py](../src/triage/application/service.py)

### Объекты модуля

- `logger = logging.getLogger(__name__)`

### Классы

- **`class IncidentService`** (L17) — Оркестрирует репозиторий, триажёр с fallback и правила жизненного цикла.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `IncidentService.__init__` | `__init__(self, repository: IncidentRepository, triager: Triager, fallback: Triager) -> None` | — | L20 |
| `IncidentService.create` | `create(self, tenant: Tenant, data: IncidentIn) -> Incident` | — | L27 |
| `IncidentService.create_stream` | `create_stream(self, tenant: Tenant, data: IncidentIn) -> Generator[ServiceEvent]` | — | L32 |
| `IncidentService.get` | `get(self, tenant: Tenant, incident_id: str) -> Incident \| None` | — | L62 |
| `IncidentService.search` | `search(self, tenant: Tenant, query: IncidentQuery) -> list[Incident]` | — | L65 |
| `IncidentService.list` | `list(self, tenant: Tenant) -> list[Incident]` | — | L68 |
| `IncidentService.resolve` | `resolve(self, tenant: Tenant, incident_id: str) -> Incident` | — | L71 |
| `IncidentService.add_note` | `add_note(self, tenant: Tenant, incident_id: str, note: Note) -> Incident` | — | L76 |

## `triage.domain` — [src/triage/domain/__init__.py](../src/triage/domain/__init__.py)

## `triage.domain.agent` — [src/triage/domain/agent.py](../src/triage/domain/agent.py)

### Классы

- **`class ToolSpec(BaseModel)`** (L9) — Инструмент, каким его видит модель. Умолчания у `is_destructive` нет: забытый флаг не превращается в «безопасно».
  - `name: str`
  - `description: str`
  - `parameters: dict[str, Any]`
  - `is_destructive: bool`
- **`class ToolCall(BaseModel)`** (L18) — Вызов, который просит модель; `id` связывает его с выводом.
  - `id: str`
  - `name: str`
  - `arguments: dict[str, Any]`
- **`class ToolResult(BaseModel)`** (L26) — Вывод инструмента для модели. Умолчания у `is_error` нет: забытый флаг не превращается в успех.
  - `content: str`
  - `is_error: bool`
- **`class SystemMessage(BaseModel)`** (L33) — Доверенные указания агенту.
  - `content: str`
- **`class UserMessage(BaseModel)`** (L39) — Задание; внутри бывает недоверенный текст.
  - `content: str`
- **`class AssistantMessage(BaseModel)`** (L45) — Ход модели: вызовы и текст рядом с ними.
  - `content: str`
  - `tool_calls: list[ToolCall]`
- **`class ToolMessage(BaseModel)`** (L52) — Вывод инструмента на вызов `call_id`.
  - `call_id: str`
  - `content: str`
- **`class LLMReply(BaseModel)`** (L62) — Ответ модели на один запрос; без вызовов `content` — готовый ответ.
  - `content: str`
  - `tool_calls: list[ToolCall]`
  - `total_tokens: int`
- **`class StopReason(StrEnum)`** (L70)
  - `COMPLETED = 'completed'`
  - `MAX_STEPS_REACHED = 'max_steps_reached'`
  - `BUDGET_EXCEEDED = 'budget_exceeded'`
  - `LOOP_DETECTED = 'loop_detected'`
  - `AWAITING_APPROVAL = 'awaiting_approval'`
- **`class ToolRecord(BaseModel)`** (L78) — Вызов в итоге запуска, без вывода; `ok` — инструмент исполнен и не вернул ошибку.
  - `name: str`
  - `arguments: dict[str, Any]`
  - `ok: bool`
- **`class AgentState(BaseModel)`** (L86) — Ход одного запуска; `messages` — всё после задания.
  - `goal: str`
  - `messages: list[AgentMessage] = []`
  - `step_count: int = 0`
  - `total_tokens: int = 0`
  - `tool_calls: list[ToolRecord] = []`
- **`class AgentResult(BaseModel)`** (L96) — Итог запуска; `step_count` — ответы модели.
  - `stop_reason: StopReason`
  - `answer: str | None`
  - `step_count: int`
  - `total_tokens: int`
  - `tool_calls: list[ToolRecord] = []`
  - `pending: ToolCall | None = None`
- **`class Approval(BaseModel)`** (L110) — Вызов, который ждёт одобрения человека: исполнен будет ровно он.
  - `id: str`
  - `tool: str`
  - `arguments: dict[str, Any]`
- **`class Investigation(BaseModel)`** (L118) — Итог расследования для человека. `awaiting_approval` без `approval` — вызов уже погашен.
  - `stop_reason: StopReason`
  - `answer: str | None`
  - `step_count: int`
  - `total_tokens: int`
  - `tool_calls: list[ToolRecord]`
  - `approval: Approval | None`

## `triage.domain.errors` — [src/triage/domain/errors.py](../src/triage/domain/errors.py)

### Классы

- **`class InvalidTransitionError(Exception)`** (L4) — Переход запрещён из текущего статуса, заметка или расследование — до конца триажа; инцидент остаётся как был.
- **`class IncidentNotFoundError(Exception)`** (L8) — Инцидента с таким id у тенанта нет; чужой — тоже «нет»: ошибка не выдаёт, что он есть.
- **`class TriageMismatchError(Exception)`** (L12) — Результат триажа относится к другому инциденту (LLM05); инцидент остаётся как был.
- **`class ModelError(Exception)`** (L16) — Модель не дала результата (недоступна, ответ нарушил контракт); у триажа — база для fallback.
- **`class KnowledgeUnavailableError(Exception)`** (L20) — Индекса тенанта нет, он не подходит или не задан каталог: чинить индекс (обычно `make index`) или настройку, а не модель.
- **`class ServiceNotAllowedError(Exception)`** (L24) — Ключу не открыт этот сервис или вся база знаний; какой из случаев и какой сервис — в ошибке не видно.
- **`class UngroundedAnswerError(Exception)`** (L28) — Порт вернул ответ с нарушением правила цитат. Не `ModelError`: повтор уже был у адаптера, это его баг.
- **`class ToolUnavailableError(Exception)`** (L32) — Источник данных инструмента недоступен: запуск агента прерывается, иначе модель придумала бы ответ без данных.
- **`class InvestigationNotFoundError(Exception)`** (L36) — Законченного расследования инцидента с этой областью базы знаний у тенанта нет.
- **`class ApprovalNotFoundError(Exception)`** (L40) — Ожидающего вызова с таким id нет: чужой, уже исполнен или заменён; какой из случаев — в ошибке не видно.
- **`class ApprovalRefusedError(Exception)`** (L44) — Инструмент отказал в одобренном вызове; вызов погашен, текст — от инструмента.

## `triage.domain.events` — [src/triage/domain/events.py](../src/triage/domain/events.py)

### Классы

- **`class ToolStarted(BaseModel)`** (L8) — Модель позвала инструмент.
  - `name: str`
- **`class ToolFinished(BaseModel)`** (L14) — Вызов инструмента закончен; `ok` — исполнен, а не отклонён.
  - `name: str`
  - `ok: bool`
- **`class Delta(BaseModel)`** (L21) — Следующая часть краткого описания — черновик: проверен только итог.
  - `text: str`
- **`class Fallback(BaseModel)`** (L27) — Триажёр отказал, дальше — запасной; `reason` — класс ошибки. Прежние `Delta` недействительны.
  - `reason: str`
- **`class Created(BaseModel)`** (L33) — Инцидент создан и оценён; последнее событие.
  - `incident: Incident`

## `triage.domain.knowledge` — [src/triage/domain/knowledge.py](../src/triage/domain/knowledge.py)

### Объекты модуля

- `SERVICE_NAME = re.compile('[a-z0-9-]{1,50}')`
- `SHARED = 'shared'`
- `ALL_SERVICES = AllServices.ALL`
- `ServiceName = …`
- `Question = Annotated[str, Field(min_length=1, max_length=1000)]`

### Классы

- **`class DocType(StrEnum)`** (L14)
  - `RUNBOOK = 'runbook'`
  - `INCIDENT = 'incident'`
- **`class AllServices(Enum)`** (L25)
  - `ALL = '*'`
- **`class SearchQuery(BaseModel)`** (L77) — Умолчания у `services` нет: забытое значение не превращается в «все».
  - `tenant: Tenant`
  - `services: ServiceScope`
  - `text: Question`
  - `doc_type: DocType | None = None`
  - `top_k: int = Field(default=5, ge=1, le=10)`
- **`class ChunkMetadata(BaseModel)`** (L87)
  - `title: str`
  - `section: str`
  - `service: str`
  - `doc_type: DocType`
- **`class RetrievedChunk(BaseModel)`** (L94)
  - `chunk_id: str`
  - `doc_id: str`
  - `content: str`
  - `score: float`
  - `metadata: ChunkMetadata`
- **`class ServiceStats(BaseModel)`** (L102) — Сколько документов и фрагментов у сервиса.
  - `service: str`
  - `documents: int`
  - `chunks: int`
- **`class Citation(BaseModel)`** (L110)
  - `chunk_id: str`
  - `quote: str`
- **`class GroundedAnswer(BaseModel)`** (L115)
  - `answer: str`
  - `citations: list[Citation]`
  - `insufficient_evidence: bool`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `search_scope` | `search_scope(allowed: ServiceScope \| None, requested: str \| None) -> ServiceScope` | — | L56 |
| `citation_errors` | `citation_errors(answer: GroundedAnswer, chunks: Sequence[RetrievedChunk]) -> list[str]` | — | L121 |

## `triage.domain.lifecycle` — [src/triage/domain/lifecycle.py](../src/triage/domain/lifecycle.py)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `start_triage` | `start_triage(incident: Incident) -> Incident` | — | L7 |
| `complete_triage` | `complete_triage(incident: Incident, result: TriageResult) -> Incident` | — | L11 |
| `resolve` | `resolve(incident: Incident) -> Incident` | — | L18 |
| `add_note` | `add_note(incident: Incident, note: Note) -> Incident` | — | L23 |

## `triage.domain.models` — [src/triage/domain/models.py](../src/triage/domain/models.py)

### Объекты модуля

- `Tenant = NewType('Tenant', str)`
- `TENANT_PATTERN = '^[a-z0-9-]{1,50}$'`

### Классы

- **`class Severity(StrEnum)`** (L15)
  - `LOW = 'low'`
  - `MEDIUM = 'medium'`
  - `HIGH = 'high'`
  - `CRITICAL = 'critical'`
- **`class IncidentIn(BaseModel)`** (L22)
  - `title: str = Field(min_length=1, max_length=200)`
  - `description: str = Field(min_length=1, max_length=10000)`
  - `source: str = Field(default='manual', max_length=100)`
  - `severity: Severity = Severity.MEDIUM`
- **`class Category(StrEnum)`** (L29)
  - `AUTH = 'auth'`
  - `DATABASE = 'database'`
  - `API = 'api'`
  - `INFRASTRUCTURE = 'infrastructure'`
  - `OTHER = 'other'`
- **`class TriagerKind(StrEnum)`** (L37)
  - `LLM = 'llm'`
  - `HEURISTIC = 'heuristic'`
- **`class TriageResult(BaseModel)`** (L42)
  - `incident_id: str`
  - `category: Category`
  - `severity: Severity`
  - `summary: str = Field(min_length=1, max_length=200)`
  - `suggested_actions: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=5)`
  - `assignee: str | None`
  - `confidence: float = Field(ge=0, le=1)`
  - `triager: TriagerKind`
- **`class IncidentStatus(StrEnum)`** (L55)
  - `NEW = 'new'`
  - `TRIAGING = 'triaging'`
  - `TRIAGED = 'triaged'`
  - `RESOLVED = 'resolved'`
- **`class Note(BaseModel)`** (L62)
  - `text: str = Field(min_length=1, max_length=2000)`
  - `created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))`
- **`class Incident(IncidentIn)`** (L67)
  - `id: str`
  - `tenant: Tenant`
  - `status: IncidentStatus = IncidentStatus.NEW`
  - `created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))`
  - `triage: TriageResult | None = None`
  - `notes: list[Note] = []`

## `triage.domain.owners` — [src/triage/domain/owners.py](../src/triage/domain/owners.py)

### Объекты модуля

- `OWNERS: dict[Category, str | None] = …`

## `triage.domain.ports` — [src/triage/domain/ports.py](../src/triage/domain/ports.py)

### Классы

- **`class Triager(Protocol)`** (L18) — Оценивает категорию, серьёзность и действия; адаптеры — эвристики и LLM.
- **`class IncidentRepository(Protocol)`** (L25) — Хранение инцидентов без правил жизненного цикла; чужих инцидентов для тенанта нет.
- **`class EmbeddingPort(Protocol)`** (L38) — Векторы текстов базы знаний.
- **`class RetrieverPort(Protocol)`** (L52) — Поиск по базе знаний тенанта.
- **`class AnswererPort(Protocol)`** (L62) — Ответ на вопрос по найденным фрагментам.
- **`class LLMPort(Protocol)`** (L69) — Модель агента.
- **`class ToolExecutorPort(Protocol)`** (L76) — Инструменты агента. Источник недоступен — `ToolUnavailableError`.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `Triager.stream` | `stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]` | — | L21 |
| `IncidentRepository.get` | `get(self, tenant: Tenant, incident_id: str) -> Incident \| None` | — | L28 |
| `IncidentRepository.list` | `list(self, tenant: Tenant) -> list[Incident]` | — | L31 |
| `IncidentRepository.save` | `save(self, incident: Incident) -> None` | — | L34 |
| `EmbeddingPort.model` | `model(self) -> str` | `@property` | L42 |
| `EmbeddingPort.embed_documents` | `embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]` | — | L45 |
| `EmbeddingPort.embed_query` | `embed_query(self, text: str) -> Sequence[float]` | — | L48 |
| `RetrieverPort.retrieve` | `retrieve(self, query: SearchQuery) -> list[RetrievedChunk]` | — | L55 |
| `RetrieverPort.stats` | `stats(self, tenant: Tenant, services: ServiceScope) -> list[ServiceStats]` | — | L58 |
| `AnswererPort.answer` | `answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer` | — | L65 |
| `LLMPort.generate` | `generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply` | — | L72 |
| `ToolExecutorPort.list_tools` | `list_tools(self) -> list[ToolSpec]` | — | L79 |
| `ToolExecutorPort.execute` | `execute(self, name: str, arguments: dict[str, Any]) -> ToolResult` | — | L82 |

## `triage.domain.similarity` — [src/triage/domain/similarity.py](../src/triage/domain/similarity.py)

### Классы

- **`class IncidentQuery(BaseModel)`** (L19)
  - `text: Question`
  - `limit: int = Field(default=5, ge=1, le=10)`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `similar` | `similar(incidents: Sequence[Incident], query: IncidentQuery) -> list[Incident]` | — | L24 |

## `triage.infrastructure` — [src/triage/infrastructure/__init__.py](../src/triage/infrastructure/__init__.py)

## `triage.infrastructure.auth` — [src/triage/infrastructure/auth.py](../src/triage/infrastructure/auth.py)

### Классы

- **`class ApiKey(BaseModel)`** (L19) — Запись о ключе: сам ключ сервис не хранит, только его SHA-256.
  - `tenant: Annotated[Tenant, StringConstraints(pattern=TENANT_PATTERN)]`
  - `hash: Annotated[str, StringConstraints(pattern='^[0-9a-f]{64}$')] = Field(repr=False)`
  - `services: ServiceScope | None = None`
- **`class ApiKeys`** (L58) — Сравнивается хеш случайного ключа, а не сам ключ: постоянное время сравнения не нужно.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `key_hash` | `key_hash(key: str) -> str` | — | L53 |
| `ApiKeys.__init__` | `__init__(self, entries: Sequence[ApiKey]) -> None` | — | L61 |
| `ApiKeys.entry_of` | `entry_of(self, key: str) -> ApiKey \| None` | — | L64 |

## `triage.infrastructure.config` — [src/triage/infrastructure/config.py](../src/triage/infrastructure/config.py)

### Классы

- **`class Settings(BaseSettings)`** (L62)
  - `model_config = …`
  - `app_name: str = 'ai-incident-triage'`
  - `env: str = 'dev'`
  - `log_level: Literal['debug', 'info', 'warning', 'error'] = 'info'`
  - `triager: TriagerKind = TriagerKind.HEURISTIC`
  - `llm_base_url: Annotated[AnyHttpUrl, AfterValidator(_without_credentials), AfterValidator(_without_query)] = AnyHttpUrl('http://localhost:11434/v1')`
  - `embedding_base_url: Annotated[AnyHttpUrl, AfterValidator(_without_embedding_credentials), AfterValidator(_without_query)] = AnyHttpUrl('http://localhost:11434/v1')`
  - `knowledge_dir: str | None = Field(default=None, min_length=1)`
  - `llm_model: str = Field(default='qwen3:8b', min_length=1)`
  - `llm_timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)`
  - `llm_max_tokens: int = Field(default=1000, ge=1, le=8192)`
  - `llm_reasoning_effort: Literal['none', 'low', 'medium', 'high'] | None = None`
  - `llm_api_key: Secret[Annotated[str, StringConstraints(pattern='^[!-~]+$')]] | None = None`
  - `api_keys: Annotated[tuple[ApiKey, ...], NoDecode, BeforeValidator(_entries)] = ()`

## `triage.infrastructure.heuristic` — [src/triage/infrastructure/heuristic.py](../src/triage/infrastructure/heuristic.py)

### Объекты модуля

- `RULES: dict[Category, list[str]] = …`

### Классы

- **`class HeuristicTriager`** (L18) — Первый адаптер порта `Triager`: правила по ключевым словам, без сети.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `HeuristicTriager.stream` | `stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]` | — | L21 |

## `triage.infrastructure.llm` — [src/triage/infrastructure/llm/__init__.py](../src/triage/infrastructure/llm/__init__.py)

## `triage.infrastructure.llm.agent` — [src/triage/infrastructure/llm/agent.py](../src/triage/infrastructure/llm/agent.py)

### Объекты модуля

- `INVALID_ARGUMENTS = 'invalid tool arguments'`
- `EMPTY_ANSWER = 'empty answer'`

### Классы

- **`class ChatAgentModel`** (L31) — Адаптер порта `LLMPort` на модели, на один запуск; `chat` — готовый, breaker — в нём.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `ChatAgentModel.__init__` | `__init__(self, chat: ChatModel, incident_id: str) -> None` | — | L37 |
| `ChatAgentModel.generate` | `generate(self, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec]) -> LLMReply` | — | L41 |

## `triage.infrastructure.llm.answerer` — [src/triage/infrastructure/llm/answerer.py](../src/triage/infrastructure/llm/answerer.py)

### Объекты модуля

- `RESPONSE_FORMAT: ResponseFormatJSONSchema = …`
- `WHOLE = '(?!(?<=\\w)\\w)'`
- `SAME_MARKS = str.maketrans("'", '"')`

### Классы

- **`class LLMAnswerer`** (L31) — Адаптер порта `AnswererPort` на модели; `chat` — готовый, breaker — в нём.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `LLMAnswerer.__init__` | `__init__(self, chat: ChatModel) -> None` | — | L34 |
| `LLMAnswerer.answer` | `answer(self, question: str, chunks: Sequence[RetrievedChunk]) -> GroundedAnswer` | — | L37 |

## `triage.infrastructure.llm.breaker` — [src/triage/infrastructure/llm/breaker.py](../src/triage/infrastructure/llm/breaker.py)

### Объекты модуля

- `FAILURE_THRESHOLD = 3`
- `COOLDOWN_SECONDS = 30`

### Классы

- **`class CircuitBreaker`** (L11) — Отказы подряд и момент, до которого вызовы не пускаются; методы — из потоков пула под одним lock.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `CircuitBreaker.__init__` | `__init__(self, clock: Callable[[], float]) -> None` | — | L17 |
| `CircuitBreaker.allow` | `allow(self) -> bool` | — | L22 |
| `CircuitBreaker.succeeded` | `succeeded(self) -> None` | — | L33 |
| `CircuitBreaker.failed` | `failed(self) -> None` | — | L38 |

## `triage.infrastructure.llm.chat` — [src/triage/infrastructure/llm/chat.py](../src/triage/infrastructure/llm/chat.py)

### Объекты модуля

- `CIRCUIT_OPEN = 'circuit open'`
- `BROKEN_FRAME = 'broken stream frame'`
- `FOREIGN_FRAME = 'foreign stream frame'`
- `CANCELLED = 'cancelled'`
- `REFUSAL = 'refusal'`
- `STOPPED: dict[str | None, str] = …`
- `INVALID_ANSWER = 'invalid answer'`
- `UNFINISHED = 'no finish_reason'`
- `ATTEMPTS = (1, 2)`
- `UTF_16 = 'utf-16'`
- `logger = logging.getLogger('triage.llm')`

### Классы

- **`class Reply(NamedTuple)`** (L106) — Дочитанный стрим: склеенные `content`, `refusal` и вызовы инструментов, `finish_reason` и `usage`.
  - `content: str`
  - `refusal: str`
  - `finish_reason: str | None`
  - `usage: _Usage | None`
  - `tool_calls: list[ChatCompletionMessageFunctionToolCallParam]`
- **`class Rejected(NamedTuple)`** (L116) — Ответ по схеме, но негодный: `feedback` — текст ошибок для модели.
  - `feedback: str`
- **`class ChatModel`** (L122) — Вызовы модели, breaker — один на экземпляр; `http_client` и `clock` — швы для тестов.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `result_of` | `result_of(stream: Generator[Delta, None, Result]) -> Result` | — | L295 |
| `ChatModel.__init__` | `__init__(self, settings: Settings, http_client: httpx2.Client \| None=None, clock: Callable[[], float]=time.monotonic) -> None` | — | L128 |
| `ChatModel.max_tokens` | `max_tokens(self) -> int` | `@property` | L144 |
| `ChatModel.admit` | `admit(self, subject: str) -> None` | — | L148 |
| `ChatModel.answer` | `answer(self, subject: str, messages: list[ChatCompletionMessageParam], response_format: ResponseFormatJSONSchema, parse: Callable[[str], Parsed], accept: Callable[[Parsed], Result \| Rejected]) -> Generator[Delta, None, Result]` | — | L154 |
| `ChatModel.turn` | `turn(self, subject: str, messages: list[ChatCompletionMessageParam], step: str, tools: list[ChatCompletionFunctionToolParam]) -> Reply` | — | L188 |
| `ChatModel.request` | `request(self, subject: str, messages: list[ChatCompletionMessageParam], step: str, *, tools: list[ChatCompletionFunctionToolParam] \| openai.Omit=openai.omit, response_format: ResponseFormatJSONSchema \| openai.Omit=openai.omit) -> Generator[Delta, None, Reply]` | — | L210 |

## `triage.infrastructure.llm.client` — [src/triage/infrastructure/llm/client.py](../src/triage/infrastructure/llm/client.py)

### Объекты модуля

- `ROUNDS = (1, 2, 3)`
- `RESPONSE_FORMAT: ResponseFormatJSONSchema = …`

### Классы

- **`class LLMTriager`** (L31) — Адаптер порта `Triager` на модели; `chat` — готовый, breaker — в нём.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `LLMTriager.__init__` | `__init__(self, chat: ChatModel, repository: IncidentRepository) -> None` | — | L34 |
| `LLMTriager.stream` | `stream(self, incident: Incident) -> Generator[TriageEvent, None, TriageResult]` | — | L38 |

## `triage.infrastructure.llm.embeddings` — [src/triage/infrastructure/llm/embeddings.py](../src/triage/infrastructure/llm/embeddings.py)

### Объекты модуля

- `MODEL = 'nomic-embed-text'`
- `DOCUMENT_PREFIX = 'search_document: '`
- `QUERY_PREFIX = 'search_query: '`
- `QUESTION_TIMEOUT_SECONDS = 15`

### Классы

- **`class NomicEmbeddings`** (L34) — Адаптер `EmbeddingPort`; вызовы — без ключа, `http_client` — шов для тестов.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `NomicEmbeddings.__init__` | `__init__(self, settings: Settings, http_client: httpx2.Client \| None=None) -> None` | — | L37 |
| `NomicEmbeddings.model` | `model(self) -> str` | `@property` | L50 |
| `NomicEmbeddings.embed_documents` | `embed_documents(self, texts: Sequence[str]) -> list[list[float]]` | — | L53 |
| `NomicEmbeddings.embed_query` | `embed_query(self, text: str) -> list[float]` | — | L56 |

## `triage.infrastructure.llm.errors` — [src/triage/infrastructure/llm/errors.py](../src/triage/infrastructure/llm/errors.py)

### Классы

- **`class LLMConfigError(Exception)`** (L7) — Окружение меняет запрос SDK в обход `Settings`: адаптер не собирается.
- **`class LLMUnavailableError(ModelError)`** (L11) — Провайдер не ответил (`openai.APIError`): сеть, таймаут, HTTP-статус (после ретраев SDK, где они положены), обрыв или событие ошибки в стриме; без тела ответа.
- **`class LLMContractError(ModelError)`** (L15) — Ответ провайдера нарушает контракт: отказ модели, `finish_reason` `length` / `content_filter`, кадр стрима не декодируется или чужой формы, ответ не по схеме и после validation retry, векторы чужой формы или с чужими номерами, негодный ход агента (нет `finish_reason`, нет ни вызовов, ни текста, аргументы вызова не разобрать, они не объект или содержат `NaN` либо бесконечность); без текста ответа.

## `triage.infrastructure.llm.prompt` — [src/triage/infrastructure/llm/prompt.py](../src/triage/infrastructure/llm/prompt.py)

### Объекты модуля

- `INCIDENT_FIELDS = {'title', 'description', 'source', 'severity'}`
- `ESCAPED_LT = '\\u003c'`
- `SYSTEM_PROMPT = …`
- `ANSWER_PROMPT = …`
- `INVESTIGATION_PROMPT = …`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `incident_message` | `incident_message(incident: Incident) -> str` | — | L32 |
| `question_message` | `question_message(question: str, chunks: Sequence[RetrievedChunk]) -> str` | — | L55 |
| `investigation_message` | `investigation_message(incident: Incident) -> str` | — | L91 |

## `triage.infrastructure.llm.schemas` — [src/triage/infrastructure/llm/schemas.py](../src/triage/infrastructure/llm/schemas.py)

### Объекты модуля

- `RANK = {severity: rank for rank, severity in enumerate(Severity)}`

### Классы

- **`class LLMTriage(BaseModel)`** (L15)
  - `model_config = ConfigDict(extra='forbid')`
  - `reasoning: str = Field(min_length=1, max_length=600)`
  - `severity: Severity`
  - `category: Category`
  - `summary: str = Field(min_length=1, max_length=200)`
  - `suggested_actions: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=5)`
  - `confidence: float = Field(ge=0, le=1)`
- **`class LLMCitation(BaseModel)`** (L39)
  - `model_config = ConfigDict(extra='forbid')`
  - `chunk_id: str`
  - `quote: str = Field(max_length=300)`
- **`class LLMAnswer(BaseModel)`** (L46)
  - `model_config = ConfigDict(extra='forbid')`
  - `reasoning: str = Field(min_length=1, max_length=600)`
  - `answer: str = Field(min_length=1, max_length=1000)`
  - `citations: list[LLMCitation] = Field(max_length=5)`
  - `insufficient_evidence: bool`
- **`class ToolArguments(BaseModel)`** (L57)
  - `model_config = ConfigDict(extra='forbid')`
  - `category: Category`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `LLMTriage.not_below_declared` | `not_below_declared(cls, severity: Severity, info: ValidationInfo) -> Severity` | `@field_validator('severity')`, `@classmethod` | L29 |

## `triage.infrastructure.llm.sdk` — [src/triage/infrastructure/llm/sdk.py](../src/triage/infrastructure/llm/sdk.py)

### Объекты модуля

- `NO_KEY = 'not-set'`
- `CONNECT_TIMEOUT_SECONDS = 5`
- `MAX_RETRIES = 2`
- `FOREIGN_SDK_ENV = ('OPENAI_CUSTOM_HEADERS', 'OPENAI_ORG_ID', 'OPENAI_PROJECT_ID')`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `sdk_client` | `sdk_client(base_url: AnyHttpUrl, key: Secret[str] \| None, timeout_seconds: float, http_client: httpx2.Client \| None) -> openai.OpenAI` | — | L22 |
| `unavailable` | `unavailable(error: openai.APIError) -> LLMUnavailableError` | — | L40 |

## `triage.infrastructure.llm.tools` — [src/triage/infrastructure/llm/tools.py](../src/triage/infrastructure/llm/tools.py)

### Объекты модуля

- `TOOLS: list[ChatCompletionFunctionToolParam] = …`
- `MAX_INCIDENTS = 5`
- `UNKNOWN_TOOL = 'unknown'`
- `MAX_OUTPUT_CHARS = 2000`
- `RUNNERS: dict[str, Callable[[Category, Tenant, IncidentRepository], dict[str, object]]] = …`

### Классы

- **`class ToolRun(NamedTuple)`** (L43) — Итог вызова: `arguments` — для истории, `output` — вывод для модели, `ok` — исполнен, а не отклонён.
  - `arguments: str`
  - `output: str`
  - `ok: bool`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `run_tool` | `run_tool(name: str, arguments: str, tenant: Tenant, repository: IncidentRepository) -> ToolRun` | — | L85 |
| `public_name` | `public_name(name: str) -> str` | — | L99 |

## `triage.infrastructure.mcp` — [src/triage/infrastructure/mcp/__init__.py](../src/triage/infrastructure/mcp/__init__.py)

## `triage.infrastructure.mcp.client_adapter` — [src/triage/infrastructure/mcp/client_adapter.py](../src/triage/infrastructure/mcp/client_adapter.py)

### Классы

- **`class McpToolExecutorAdapter`** (L17) — `ToolExecutorPort` поверх MCP-сервера в том же процессе. Зовётся из потока без цикла событий: у каждого запроса свой цикл и клиент.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `McpToolExecutorAdapter.__init__` | `__init__(self, server: Server) -> None` | — | L20 |
| `McpToolExecutorAdapter.list_tools` | `list_tools(self) -> list[ToolSpec]` | — | L23 |
| `McpToolExecutorAdapter.execute` | `execute(self, name: str, arguments: dict[str, Any]) -> ToolResult` | — | L26 |

## `triage.infrastructure.mcp.http` — [src/triage/infrastructure/mcp/http.py](../src/triage/infrastructure/mcp/http.py)

### Классы

- **`class McpResponse(Response)`** (L40) — Ответ, который пишет приложение протокола; тело запроса маршрут не читал.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `access_of_request` | `access_of_request(ctx: ServerRequestContext[Any, Any]) -> Access` | — | L19 |
| `mcp_over_http` | `async mcp_over_http(server: Server) -> AsyncIterator[ASGIApp]` | `@asynccontextmanager` | L27 |
| `McpResponse.__init__` | `__init__(self, app: ASGIApp, access: Access) -> None` | — | L43 |

## `triage.infrastructure.mcp.server` — [src/triage/infrastructure/mcp/server.py](../src/triage/infrastructure/mcp/server.py)

### Объекты модуля

- `logger = logging.getLogger(__name__)`
- `SOURCE_UNAVAILABLE = -32050`
- `STATS_URI = 'kb://stats'`
- `MAX_TEXT_CHARS = 2000`

### Классы

- **`class Access(NamedTuple)`** (L76) — Чьи данные открыты запросу; `services=None` — базы знаний у ключа нет.
  - `tenant: Tenant`
  - `services: ServiceScope | None`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `build_server` | `build_server(incidents: IncidentService, retriever: RetrieverPort \| None, access_of: AccessOf) -> Server` | — | L116 |

## `triage.infrastructure.memory` — [src/triage/infrastructure/memory.py](../src/triage/infrastructure/memory.py)

### Классы

- **`class InMemoryIncidentRepository`** (L6) — Словарь инцидентов по id у каждого тенанта; БД подключим позже по программе курса.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `InMemoryIncidentRepository.__init__` | `__init__(self) -> None` | — | L13 |
| `InMemoryIncidentRepository.get` | `get(self, tenant: Tenant, incident_id: str) -> Incident \| None` | — | L16 |
| `InMemoryIncidentRepository.list` | `list(self, tenant: Tenant) -> list[Incident]` | — | L19 |
| `InMemoryIncidentRepository.save` | `save(self, incident: Incident) -> None` | — | L22 |

## `triage.infrastructure.retrieval` — [src/triage/infrastructure/retrieval/__init__.py](../src/triage/infrastructure/retrieval/__init__.py)

## `triage.infrastructure.retrieval.chunking` — [src/triage/infrastructure/retrieval/chunking.py](../src/triage/infrastructure/retrieval/chunking.py)

### Классы

- **`class CorpusError(ValueError)`** (L17) — Корпус неверен. Чанкер даёт только причину, путь в корпусе добавляет `read_corpus`.
- **`class Chunk(NamedTuple)`** (L21)
  - `chunk_id: str`
  - `doc_id: str`
  - `title: str`
  - `section: str`
  - `service: str`
  - `doc_type: DocType`
  - `content: str`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `chunk_document` | `chunk_document(doc_id: str, text: str) -> list[Chunk]` | — | L31 |

## `triage.infrastructure.retrieval.corpus` — [src/triage/infrastructure/retrieval/corpus.py](../src/triage/infrastructure/retrieval/corpus.py)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `read_corpus` | `read_corpus(corpus: Path) -> dict[Tenant, list[Chunk]]` | — | L14 |

## `triage.infrastructure.retrieval.database` — [src/triage/infrastructure/retrieval/database.py](../src/triage/infrastructure/retrieval/database.py)

### Объекты модуля

- `FORMAT = 1`
- `LABEL = 'SELECT tenant, model, format FROM meta'`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `open_index` | `open_index(path: Path) -> closing[sqlite3.Connection]` | — | L11 |

## `triage.infrastructure.retrieval.fusion` — [src/triage/infrastructure/retrieval/fusion.py](../src/triage/infrastructure/retrieval/fusion.py)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `rrf` | `rrf(rankings: Sequence[Sequence[str]]) -> list[tuple[str, float]]` | — | L8 |

## `triage.infrastructure.retrieval.index` — [src/triage/infrastructure/retrieval/index.py](../src/triage/infrastructure/retrieval/index.py)

### Классы

- **`class IndexingError(ValueError)`** (L35) — Индекс не построен. В тексте — тенант или файл и причина, без текста документов.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `index_corpus` | `index_corpus(corpus: Path, index_dir: Path, embeddings: EmbeddingPort) -> None` | — | L39 |

## `triage.infrastructure.retrieval.retriever` — [src/triage/infrastructure/retrieval/retriever.py](../src/triage/infrastructure/retrieval/retriever.py)

### Классы

- **`class SqliteHybridRetriever`** (L46)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `SqliteHybridRetriever.__init__` | `__init__(self, index_dir: Path, embeddings: EmbeddingPort) -> None` | — | L47 |
| `SqliteHybridRetriever.check` | `check(self, tenant: Tenant) -> None` | — | L51 |
| `SqliteHybridRetriever.retrieve` | `retrieve(self, query: SearchQuery) -> list[RetrievedChunk]` | — | L58 |
| `SqliteHybridRetriever.stats` | `stats(self, tenant: Tenant, services: ServiceScope) -> list[ServiceStats]` | — | L61 |

## `triage.main` — [src/triage/main.py](../src/triage/main.py)

### Объекты модуля

- `LOG_FORMAT = '%(asctime)s %(levelname)s %(name)s %(message)s'`
- `MAX_BODY_BYTES = 128 * 1024`
- `router = APIRouter()`
- `logger = logging.getLogger(__name__)`
- `InjectedService = Annotated[IncidentService, Depends(get_service)]`
- `BearerKey = …`
- `InjectedApiKey = Annotated[ApiKey, Depends(get_api_key)]`
- `InjectedTenant = Annotated[Tenant, Depends(get_tenant)]`
- `InjectedInvestigations = Annotated[InvestigationService, Depends(get_investigations)]`
- `NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {'model': ErrorMessage, 'description': 'Incident not found'}}`
- `UNAUTHORIZED: dict[int | str, dict[str, Any]] = …`
- `BAD_BODY: dict[int | str, dict[str, Any]] = …`
- `FORBIDDEN: dict[int | str, dict[str, Any]] = …`
- `UNAVAILABLE: dict[int | str, dict[str, Any]] = …`
- `INVESTIGATION = …`
- `NO_INCIDENT = 'incident not found'`
- `NO_INVESTIGATION = 'investigation not found: run it with this key first'`
- `NO_APPROVAL = …`

### Классы

- **`class KnowledgeAccess(NamedTuple)`** (L211) — Чьи документы и каких сервисов открыты ключу.
  - `tenant: Tenant`
  - `services: ServiceScope`
- **`class ErrorMessage(BaseModel)`** (L237) — Тело ошибки с одним сообщением: `{"detail": "..."}`.
  - `detail: str`
- **`class KnowledgeQuestion(BaseModel)`** (L243)
  - `model_config = ConfigDict(extra='forbid')`
  - `question: Question`
  - `service: ServiceName | None = None`
  - `doc_type: DocType | None = None`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `create_app` | `create_app(settings: Settings, llm_http_client: httpx2.Client \| None=None) -> FastAPI` | — | L82 |
| `app_from_env` | `app_from_env() -> FastAPI` | — | L156 |
| `get_service` | `get_service(request: Request) -> IncidentService` | — | L179 |
| `get_api_key` | `get_api_key(request: Request, key: BearerKey) -> ApiKey` | — | L190 |
| `get_tenant` | `get_tenant(entry: InjectedApiKey) -> Tenant` | — | L204 |
| `get_knowledge_access` | `get_knowledge_access(entry: InjectedApiKey) -> KnowledgeAccess` | — | L218 |
| `get_knowledge` | `get_knowledge(request: Request) -> KnowledgeService` | — | L223 |
| `get_investigations` | `get_investigations(request: Request) -> InvestigationService` | — | L229 |
| `refuse_service` | `refuse_service(request: Request, error: ServiceNotAllowedError) -> JSONResponse` | — | L297 |
| `reject_invalid_request` | `reject_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse` | — | L302 |
| `health` | `health() -> dict[str, str]` | `@router.get('/health')` | L308 |
| `create_incident` | `create_incident(payload: IncidentIn, tenant: InjectedTenant, service: InjectedService) -> Incident` | `@router.post('/incidents', status_code=201, responses=UNAUTHORIZED \| BAD_BODY)` | L313 |
| `open_stream` | `open_stream(payload: IncidentIn, tenant: InjectedTenant, service: InjectedService) -> Iterator[Iterator[ServiceEvent]]` | — | L317 |
| `stream_incident` | `stream_incident(events: Annotated[Iterator[ServiceEvent], Depends(open_stream)]) -> Iterator[ServerSentEvent]` | `@router.post('/incidents/stream', response_class=EventSourceResponse, responses=UNAUTHORIZED \| BAD_BODY)` | L326 |
| `list_incidents` | `list_incidents(tenant: InjectedTenant, service: InjectedService) -> list[Incident]` | `@router.get('/incidents', responses=UNAUTHORIZED)` | L332 |
| `get_incident` | `get_incident(incident_id: str, tenant: InjectedTenant, service: InjectedService) -> Incident` | `@router.get('/incidents/{incident_id}', responses=UNAUTHORIZED \| NOT_FOUND)` | L337 |
| `resolve_incident` | `resolve_incident(incident_id: str, tenant: InjectedTenant, service: InjectedService) -> Incident` | `@router.post('/incidents/{incident_id}/resolve', responses={**UNAUTHORIZED, **NOT_FOUND, 409: {'model': ErrorMessage, 'description': 'Incident already resolved'}})` | L352 |
| `ask_knowledge` | `ask_knowledge(payload: KnowledgeQuestion, access: Annotated[KnowledgeAccess, Depends(get_knowledge_access)], knowledge: Annotated[KnowledgeService, Depends(get_knowledge)]) -> GroundedAnswer` | `@router.post('/knowledge/ask', responses=UNAUTHORIZED \| FORBIDDEN \| BAD_BODY \| UNAVAILABLE)` | L362 |
| `investigate_incident` | `investigate_incident(incident_id: str, access: Annotated[KnowledgeAccess, Depends(get_knowledge_access)], investigations: InjectedInvestigations) -> Investigation` | `@router.post('/incidents/{incident_id}/investigate', description=INVESTIGATION, responses={**UNAUTHORIZED, **FORBIDDEN, **NOT_FOUND, 409: {'model': ErrorMessage, 'description': 'Triage is not finished'}, 503: {'model': ErrorMessage, 'description': 'The model, the embeddings or the index is unavailable: `detail` says what to do'}})` | L385 |
| `get_investigation` | `get_investigation(incident_id: str, entry: InjectedApiKey, investigations: InjectedInvestigations) -> Investigation` | `@router.get('/incidents/{incident_id}/investigation', description=f"Last finished run of this key's services.\n\n{INVESTIGATION}", responses={**UNAUTHORIZED, 404: {'model': ErrorMessage, 'description': 'No result for this key'}})` | L409 |
| `approve_call` | `approve_call(approval_id: str, entry: InjectedApiKey, investigations: InjectedInvestigations) -> Incident` | `@router.post('/approvals/{approval_id}', description='Executes the shown call once. After `500` check the notes of the incident before a new run: the note may be saved.', responses={**UNAUTHORIZED, 404: {'model': ErrorMessage, 'description': 'No such approval for this key'}, 409: {'model': ErrorMessage, 'description': 'The tool refused the call: no note was saved and the approval is used, start a new run'}})` | L425 |
| `serve_mcp` | `serve_mcp(request: Request, entry: InjectedApiKey) -> McpResponse` | `@router.post('/mcp', include_in_schema=False)` | L436 |
