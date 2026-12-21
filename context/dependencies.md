# Зависимости

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

## Внутренний граф импортов

```mermaid
graph LR
    triage["triage"]
    triage_application["triage.application"]
    triage_application_service["triage.application.service"]
    triage_domain["triage.domain"]
    triage_domain_errors["triage.domain.errors"]
    triage_domain_events["triage.domain.events"]
    triage_domain_lifecycle["triage.domain.lifecycle"]
    triage_domain_models["triage.domain.models"]
    triage_domain_owners["triage.domain.owners"]
    triage_domain_ports["triage.domain.ports"]
    triage_infrastructure["triage.infrastructure"]
    triage_infrastructure_auth["triage.infrastructure.auth"]
    triage_infrastructure_config["triage.infrastructure.config"]
    triage_infrastructure_heuristic["triage.infrastructure.heuristic"]
    triage_infrastructure_llm["triage.infrastructure.llm"]
    triage_infrastructure_llm_breaker["triage.infrastructure.llm.breaker"]
    triage_infrastructure_llm_chat["triage.infrastructure.llm.chat"]
    triage_infrastructure_llm_client["triage.infrastructure.llm.client"]
    triage_infrastructure_llm_errors["triage.infrastructure.llm.errors"]
    triage_infrastructure_llm_prompt["triage.infrastructure.llm.prompt"]
    triage_infrastructure_llm_schemas["triage.infrastructure.llm.schemas"]
    triage_infrastructure_llm_tools["triage.infrastructure.llm.tools"]
    triage_infrastructure_memory["triage.infrastructure.memory"]
    triage_main["triage.main"]
    triage_application_service --> triage_domain
    triage_application_service --> triage_domain_errors
    triage_application_service --> triage_domain_events
    triage_application_service --> triage_domain_lifecycle
    triage_application_service --> triage_domain_models
    triage_application_service --> triage_domain_ports
    triage_domain_events --> triage_domain_models
    triage_domain_lifecycle --> triage_domain_errors
    triage_domain_lifecycle --> triage_domain_models
    triage_domain_owners --> triage_domain_models
    triage_domain_ports --> triage_domain_events
    triage_domain_ports --> triage_domain_models
    triage_infrastructure_auth --> triage_domain_models
    triage_infrastructure_config --> triage_domain_models
    triage_infrastructure_config --> triage_infrastructure_auth
    triage_infrastructure_heuristic --> triage_domain_events
    triage_infrastructure_heuristic --> triage_domain_models
    triage_infrastructure_heuristic --> triage_domain_owners
    triage_infrastructure_llm_chat --> triage_domain_events
    triage_infrastructure_llm_chat --> triage_infrastructure_config
    triage_infrastructure_llm_chat --> triage_infrastructure_llm_breaker
    triage_infrastructure_llm_chat --> triage_infrastructure_llm_errors
    triage_infrastructure_llm_client --> triage_domain_events
    triage_infrastructure_llm_client --> triage_domain_models
    triage_infrastructure_llm_client --> triage_domain_owners
    triage_infrastructure_llm_client --> triage_domain_ports
    triage_infrastructure_llm_client --> triage_infrastructure_config
    triage_infrastructure_llm_client --> triage_infrastructure_llm_chat
    triage_infrastructure_llm_client --> triage_infrastructure_llm_errors
    triage_infrastructure_llm_client --> triage_infrastructure_llm_prompt
    triage_infrastructure_llm_client --> triage_infrastructure_llm_schemas
    triage_infrastructure_llm_client --> triage_infrastructure_llm_tools
    triage_infrastructure_llm_errors --> triage_domain_errors
    triage_infrastructure_llm_prompt --> triage_domain_models
    triage_infrastructure_llm_schemas --> triage_domain_models
    triage_infrastructure_llm_tools --> triage_domain_models
    triage_infrastructure_llm_tools --> triage_domain_owners
    triage_infrastructure_llm_tools --> triage_domain_ports
    triage_infrastructure_llm_tools --> triage_infrastructure_llm_schemas
    triage_infrastructure_memory --> triage_domain_models
    triage_main --> triage_application_service
    triage_main --> triage_domain_errors
    triage_main --> triage_domain_events
    triage_main --> triage_domain_models
    triage_main --> triage_infrastructure_auth
    triage_main --> triage_infrastructure_config
    triage_main --> triage_infrastructure_heuristic
    triage_main --> triage_infrastructure_llm_client
    triage_main --> triage_infrastructure_memory
```

- **Точки входа** (не импортируются внутри пакета): `triage`, `triage.application`, `triage.infrastructure`, `triage.infrastructure.llm`, `triage.main`
- **Хабы** (импортируются ≥ 2 модулями): `triage.domain.models` (14), `triage.domain.events` (6), `triage.domain.errors` (4), `triage.domain.owners` (3), `triage.domain.ports` (3), `triage.infrastructure.config` (3), `triage.infrastructure.auth` (2), `triage.infrastructure.llm.errors` (2), `triage.infrastructure.llm.schemas` (2)

## Сторонние пакеты

Из `pyproject.toml`; версии — из `uv.lock`.

| Пакет | Группа | Ограничение | Версия | Где используется |
| :--- | :--- | :--- | :--- | :--- |
| `fastapi` | runtime | `>=0.166.0` | 0.166.0 | `src/triage/main.py`, `tests/apps.py`, `tests/test_api_auth.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py` |
| `httpx2` | runtime | `>=2.18.1` | 2.18.1 | `src/triage/infrastructure/llm/chat.py`, `src/triage/infrastructure/llm/client.py`, `src/triage/main.py`, `tests/apps.py`, `tests/llm_fakes.py`, `tests/test_api_auth.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py`, `tests/test_llm.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tools.py` |
| `openai` | runtime | `==3.66.0` | 3.66.0 | `src/triage/infrastructure/llm/chat.py`, `src/triage/infrastructure/llm/client.py`, `src/triage/infrastructure/llm/tools.py`, `tests/test_llm.py` |
| `pydantic` | runtime | `>=2.14.4` | 2.14.4 | `src/triage/domain/events.py`, `src/triage/domain/models.py`, `src/triage/infrastructure/auth.py`, `src/triage/infrastructure/config.py`, `src/triage/infrastructure/llm/chat.py`, `src/triage/infrastructure/llm/client.py`, `src/triage/infrastructure/llm/schemas.py`, `src/triage/infrastructure/llm/tools.py`, `src/triage/main.py`, `tests/test_app.py`, `tests/test_config.py`, `tests/test_llm.py`, `tests/test_llm_breaker.py`, `tests/test_llm_contract.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_models.py` |
| `pydantic-settings` | runtime | `>=2.16.4` | 2.16.4 | `src/triage/infrastructure/config.py`, `tests/apps.py`, `tests/test_config.py` |
| `uvicorn` | runtime | `>=0.56.0` | 0.56.0 | `src/triage/__init__.py` |
| `cosmic-ray` | dev | `>=8.9.0` | 8.9.0 | CLI в `Makefile` |
| `coverage` | dev | `>=7.18.0` | 7.18.0 | CLI в `Makefile` |
| `hypothesis` | dev | `>=6.170.40` | 6.170.40 | `tests/conftest.py`, `tests/test_api_fuzz.py`, `tests/test_properties.py` |
| `import-linter` | dev | `>=2.17` | 2.17 | напрямую не импортируется |
| `mutmut` | dev | `>=3.10.0` | 3.10.0 | CLI в `Makefile` |
| `mypy` | dev | `>=2.4.1` | 2.4.1 | CLI в `Makefile` |
| `pip-audit` | dev | `>=2.10.1` | 2.10.1 | CLI в `Makefile` |
| `pytest` | dev | `>=9.2.0` | 9.2.0 | `tests/conftest.py`, `tests/leaks.py`, `tests/llm_fakes.py`, `tests/test_api.py`, `tests/test_api_auth.py`, `tests/test_api_contract.py`, `tests/test_api_fuzz.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py`, `tests/test_auth.py`, `tests/test_body_limit.py`, `tests/test_config.py`, `tests/test_lifecycle.py`, `tests/test_llm.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`, `tests/test_llm_tools.py`, `tests/test_make_api_key.py`, `tests/test_memory.py`, `tests/test_models.py`, `tests/test_properties.py`, `tests/test_service.py`, `tests/test_validation.py` |
| `ruff` | dev | `>=0.17.7` | 0.17.7 | CLI в `Makefile` |
| `schemathesis` | dev | `==4.35.3` | 4.35.3 | `tests/test_api_fuzz.py` |

## Импортируются, но не объявлены в `pyproject.toml`

- `anyio` — в `tests/test_api_stream.py`, `tests/test_api_tenants.py`
- `apps` — в `tests/conftest.py`, `tests/test_api.py`, `tests/test_api_auth.py`, `tests/test_api_contract.py`, `tests/test_api_fuzz.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_app.py`, `tests/test_body_limit.py`, `tests/test_config.py`, `tests/test_llm.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tools.py`, `tests/test_properties.py`, `tests/test_validation.py`
- `fakes` — в `tests/test_api.py`, `tests/test_api_stream.py`, `tests/test_api_tenants.py`, `tests/test_heuristic.py`, `tests/test_lifecycle.py`, `tests/test_llm.py`, `tests/test_llm_breaker.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tools.py`, `tests/test_memory.py`, `tests/test_service.py`
- `leaks` — в `tests/test_api_auth.py`, `tests/test_config.py`
- `llm_fakes` — в `tests/conftest.py`, `tests/test_api_auth.py`, `tests/test_api_stream.py`, `tests/test_app.py`, `tests/test_llm.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`, `tests/test_llm_tools.py`
- `llm_records` — в `tests/test_api_stream.py`, `tests/test_app.py`, `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_tool_calls.py`
- `pydantic_core` — в `src/triage/infrastructure/llm/chat.py`
- `test_api_stream` — в `tests/test_llm_frames.py`
- `test_app` — в `tests/test_llm_breaker.py`, `tests/test_llm_frames.py`
- `test_llm` — в `tests/test_llm_breaker.py`, `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_prompt.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tools.py`
- `test_llm_breaker` — в `tests/test_llm_cancel.py`, `tests/test_llm_contract.py`, `tests/test_llm_frames.py`, `tests/test_llm_log.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`, `tests/test_llm_tools.py`
- `test_llm_recent_incidents` — в `tests/test_llm_events.py`
- `test_llm_tool_calls` — в `tests/test_llm_cancel.py`, `tests/test_llm_events.py`, `tests/test_llm_frames.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`
- `test_llm_tool_output` — в `tests/test_llm_recent_incidents.py`
- `test_llm_tools` — в `tests/test_llm_cancel.py`, `tests/test_llm_events.py`, `tests/test_llm_recent_incidents.py`, `tests/test_llm_surrogates.py`, `tests/test_llm_tool_calls.py`, `tests/test_llm_tool_errors.py`, `tests/test_llm_tool_output.py`
