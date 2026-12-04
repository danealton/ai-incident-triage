# Сигнатуры

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

## `triage` — [src/triage/__init__.py](../src/triage/__init__.py)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `main` | `main() -> None` | — | L4 |

## `triage.application` — [src/triage/application/__init__.py](../src/triage/application/__init__.py)

## `triage.application.service` — [src/triage/application/service.py](../src/triage/application/service.py)

### Классы

- **`class IncidentService`** (L11) — Оркестрирует репозиторий, триажёр и правила жизненного цикла.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `IncidentService.__init__` | `__init__(self, repository: IncidentRepository, triager: Triager) -> None` | — | L14 |
| `IncidentService.create` | `create(self, data: IncidentIn) -> Incident` | — | L18 |
| `IncidentService.get` | `get(self, incident_id: str) -> Incident \| None` | — | L26 |
| `IncidentService.list` | `list(self) -> list[Incident]` | — | L29 |
| `IncidentService.resolve` | `resolve(self, incident_id: str) -> Incident` | — | L32 |

## `triage.domain` — [src/triage/domain/__init__.py](../src/triage/domain/__init__.py)

## `triage.domain.errors` — [src/triage/domain/errors.py](../src/triage/domain/errors.py)

### Классы

- **`class InvalidTransitionError(Exception)`** (L4) — Переход запрещён из текущего статуса; инцидент остаётся как был.
- **`class IncidentNotFoundError(Exception)`** (L8) — Инцидента с таким id нет.

## `triage.domain.lifecycle` — [src/triage/domain/lifecycle.py](../src/triage/domain/lifecycle.py)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `start_triage` | `start_triage(incident: Incident) -> Incident` | — | L7 |
| `complete_triage` | `complete_triage(incident: Incident, result: TriageResult) -> Incident` | — | L11 |
| `resolve` | `resolve(incident: Incident) -> Incident` | — | L15 |

## `triage.domain.models` — [src/triage/domain/models.py](../src/triage/domain/models.py)

### Классы

- **`class Severity(StrEnum)`** (L9)
  - `LOW = 'low'`
  - `MEDIUM = 'medium'`
  - `HIGH = 'high'`
  - `CRITICAL = 'critical'`
- **`class IncidentIn(BaseModel)`** (L16)
  - `title: str = Field(min_length=1, max_length=200)`
  - `description: str = Field(min_length=1, max_length=10000)`
  - `source: str = Field(default='manual', max_length=100)`
  - `severity: Severity = Severity.MEDIUM`
- **`class TriageResult(BaseModel)`** (L23)
  - `incident_id: str`
  - `tags: list[str]`
  - `assignee: str | None`
  - `suggested_fix: str`
  - `confidence: float = Field(ge=0, le=1)`
- **`class IncidentStatus(StrEnum)`** (L31)
  - `NEW = 'new'`
  - `TRIAGING = 'triaging'`
  - `TRIAGED = 'triaged'`
  - `RESOLVED = 'resolved'`
- **`class Incident(IncidentIn)`** (L38)
  - `id: str`
  - `status: IncidentStatus = IncidentStatus.NEW`
  - `created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))`
  - `triage: TriageResult | None = None`

## `triage.domain.ports` — [src/triage/domain/ports.py](../src/triage/domain/ports.py)

### Классы

- **`class Triager(Protocol)`** (L8) — Подбирает теги, ответственного и исправление; адаптеры — эвристики, позже LLM.
- **`class IncidentRepository(Protocol)`** (L15) — Хранение инцидентов без правил жизненного цикла.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `Triager.triage` | `triage(self, incident: Incident) -> TriageResult` | — | L11 |
| `IncidentRepository.get` | `get(self, incident_id: str) -> Incident \| None` | — | L18 |
| `IncidentRepository.list` | `list(self) -> list[Incident]` | — | L21 |
| `IncidentRepository.save` | `save(self, incident: Incident) -> None` | — | L24 |

## `triage.infrastructure` — [src/triage/infrastructure/__init__.py](../src/triage/infrastructure/__init__.py)

## `triage.infrastructure.config` — [src/triage/infrastructure/config.py](../src/triage/infrastructure/config.py)

### Объекты модуля

- `settings = Settings()`

### Классы

- **`class Settings(BaseSettings)`** (L6)
  - `model_config = SettingsConfigDict(env_prefix='TRIAGE_', env_file='.env')`
  - `app_name: str = 'ai-incident-triage'`
  - `env: str = 'dev'`
  - `log_level: str = 'info'`

## `triage.infrastructure.heuristic` — [src/triage/infrastructure/heuristic.py](../src/triage/infrastructure/heuristic.py)

### Объекты модуля

- `RULES: dict[str, tuple[list[str], str]] = …`

### Классы

- **`class HeuristicTriager`** (L13) — Первый адаптер порта `Triager`: правила по ключевым словам, без сети.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `HeuristicTriager.triage` | `triage(self, incident: Incident) -> TriageResult` | — | L16 |

## `triage.infrastructure.memory` — [src/triage/infrastructure/memory.py](../src/triage/infrastructure/memory.py)

### Классы

- **`class InMemoryIncidentRepository`** (L6) — Словарь инцидентов по id; БД подключим позже по программе курса.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `InMemoryIncidentRepository.__init__` | `__init__(self) -> None` | — | L9 |
| `InMemoryIncidentRepository.get` | `get(self, incident_id: str) -> Incident \| None` | — | L12 |
| `InMemoryIncidentRepository.list` | `list(self) -> list[Incident]` | — | L15 |
| `InMemoryIncidentRepository.save` | `save(self, incident: Incident) -> None` | — | L18 |

## `triage.main` — [src/triage/main.py](../src/triage/main.py)

### Объекты модуля

- `MAX_BODY_BYTES = 128 * 1024`
- `app = FastAPI(title=settings.app_name, version='0.1.0')`
- `InjectedService = Annotated[IncidentService, Depends(get_service)]`
- `NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {'model': ErrorMessage, 'description': 'Incident not found'}}`

### Классы

- **`class BodySizeLimit`** (L24) — Тело больше лимита — 413 до разбора JSON; читается не дальше лимита + 1 байт.
- **`class ErrorMessage(BaseModel)`** (L75) — Тело ошибки `HTTPException`: `{"detail": "..."}`.
  - `detail: str`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `get_service` | `get_service() -> IncidentService` | — | L68 |
| `reject_invalid_request` | `reject_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse` | `@app.exception_handler(RequestValidationError)` | L88 |
| `health` | `health() -> dict[str, str]` | `@app.get('/health')` | L94 |
| `create_incident` | `create_incident(payload: IncidentIn, service: InjectedService) -> Incident` | `@app.post('/incidents', status_code=201, responses={400: {'model': ErrorMessage, 'description': 'Body cannot be decoded'}, 413: {'description': 'Request body larger than 128 KiB'}})` | L106 |
| `list_incidents` | `list_incidents(service: InjectedService) -> list[Incident]` | `@app.get('/incidents')` | L111 |
| `get_incident` | `get_incident(incident_id: str, service: InjectedService) -> Incident` | `@app.get('/incidents/{incident_id}', responses=NOT_FOUND)` | L116 |
| `resolve_incident` | `resolve_incident(incident_id: str, service: InjectedService) -> Incident` | `@app.post('/incidents/{incident_id}/resolve', responses={**NOT_FOUND, 409: {'model': ErrorMessage, 'description': 'Incident already resolved'}})` | L130 |
| `BodySizeLimit.__init__` | `__init__(self, app: ASGIApp, max_bytes: int) -> None` | — | L30 |
