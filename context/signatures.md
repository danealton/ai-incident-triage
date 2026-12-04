# Сигнатуры

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

## `triage` — [src/triage/__init__.py](../src/triage/__init__.py)

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `main` | `main() -> None` | — | L4 |

## `triage.config` — [src/triage/config.py](../src/triage/config.py)

### Объекты модуля

- `settings = Settings()`

### Классы

- **`class Settings(BaseSettings)`** (L6)
  - `model_config = SettingsConfigDict(env_prefix='TRIAGE_', env_file='.env')`
  - `app_name: str = 'ai-incident-triage'`
  - `env: str = 'dev'`
  - `log_level: str = 'info'`

## `triage.main` — [src/triage/main.py](../src/triage/main.py)

### Объекты модуля

- `app = FastAPI(title=settings.app_name, version='0.1.0')`
- `InjectedStore = Annotated[IncidentStore, Depends(get_store)]`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `get_store` | `get_store() -> IncidentStore` | — | L20 |
| `reject_invalid_request` | `reject_invalid_request(request: Request, error: RequestValidationError) -> JSONResponse` | `@app.exception_handler(RequestValidationError)` | L28 |
| `health` | `health() -> dict[str, str]` | `@app.get('/health')` | L34 |
| `create_incident` | `create_incident(payload: IncidentIn, store: InjectedStore) -> Incident` | `@app.post('/incidents', status_code=201)` | L39 |
| `list_incidents` | `list_incidents(store: InjectedStore) -> list[Incident]` | `@app.get('/incidents')` | L47 |
| `get_incident` | `get_incident(incident_id: str, store: InjectedStore) -> Incident` | `@app.get('/incidents/{incident_id}')` | L52 |
| `resolve_incident` | `resolve_incident(incident_id: str, store: InjectedStore) -> Incident` | `@app.post('/incidents/{incident_id}/resolve')` | L57 |

## `triage.models` — [src/triage/models.py](../src/triage/models.py)

### Классы

- **`class Severity(StrEnum)`** (L9)
  - `LOW = 'low'`
  - `MEDIUM = 'medium'`
  - `HIGH = 'high'`
  - `CRITICAL = 'critical'`
- **`class IncidentIn(BaseModel)`** (L16)
  - `title: str = Field(min_length=1, max_length=200)`
  - `description: str = Field(min_length=1)`
  - `source: str = 'manual'`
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

## `triage.service` — [src/triage/service.py](../src/triage/service.py)

### Объекты модуля

- `RULES: dict[str, tuple[list[str], str]] = …`

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `triage` | `triage(incident: Incident) -> TriageResult` | — | L13 |

## `triage.store` — [src/triage/store.py](../src/triage/store.py)

### Классы

- **`class InvalidTransitionError(Exception)`** (L8) — Переход запрещён из текущего статуса; инцидент остаётся как был.
- **`class IncidentNotFoundError(Exception)`** (L12) — Инцидента с таким id в сторе нет.
- **`class IncidentStore`** (L16) — In-memory хранилище инцидентов. БД подключим позже по программе курса.

### Функции и методы

| Символ | Сигнатура | Декораторы | Строка |
| :--- | :--- | :--- | :--- |
| `IncidentStore.__init__` | `__init__(self) -> None` | — | L19 |
| `IncidentStore.add` | `add(self, data: IncidentIn) -> Incident` | — | L22 |
| `IncidentStore.list` | `list(self) -> list[Incident]` | — | L27 |
| `IncidentStore.get` | `get(self, incident_id: str) -> Incident \| None` | — | L30 |
| `IncidentStore.start_triage` | `start_triage(self, incident_id: str) -> Incident` | — | L33 |
| `IncidentStore.save_triage` | `save_triage(self, result: TriageResult) -> Incident` | — | L36 |
| `IncidentStore.resolve` | `resolve(self, incident_id: str) -> Incident` | — | L41 |
