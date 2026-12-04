# Зависимости

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

## Внутренний граф импортов

```mermaid
graph LR
    triage["triage"]
    triage_config["triage.config"]
    triage_main["triage.main"]
    triage_models["triage.models"]
    triage_service["triage.service"]
    triage_store["triage.store"]
    triage_main --> triage_config
    triage_main --> triage_models
    triage_main --> triage_service
    triage_main --> triage_store
    triage_service --> triage_models
    triage_store --> triage_models
```

- **Точки входа** (не импортируются внутри пакета): `triage`, `triage.main`
- **Хабы** (импортируются ≥ 2 модулями): `triage.models` (3)

## Сторонние пакеты

Из `pyproject.toml`; версии — из `uv.lock`.

| Пакет | Группа | Ограничение | Версия | Где используется |
| :--- | :--- | :--- | :--- | :--- |
| `fastapi` | runtime | `>=0.165.0` | 0.165.0 | `src/triage/main.py`, `tests/test_api.py`, `tests/test_properties.py`, `tests/test_validation.py` |
| `pydantic` | runtime | `>=2.14.4` | 2.14.4 | `src/triage/models.py` |
| `pydantic-settings` | runtime | `>=2.16.3` | 2.16.3 | `src/triage/config.py` |
| `uvicorn` | runtime | `>=0.54.0` | 0.54.0 | `src/triage/__init__.py` |
| `cosmic-ray` | dev | `>=8.9.0` | 8.9.0 | CLI в `Makefile` |
| `coverage` | dev | `>=7.18.0` | 7.18.0 | CLI в `Makefile` |
| `httpx2` | dev | `>=2.16.2` | 2.16.2 | напрямую не импортируется |
| `hypothesis` | dev | `>=6.170.28` | 6.170.28 | `tests/conftest.py`, `tests/test_properties.py` |
| `mutmut` | dev | `>=3.9.0` | 3.9.0 | CLI в `Makefile` |
| `mypy` | dev | `>=2.4.1` | 2.4.1 | CLI в `Makefile` |
| `pytest` | dev | `>=9.2.0` | 9.2.0 | `tests/conftest.py`, `tests/test_properties.py`, `tests/test_store.py`, `tests/test_validation.py` |
| `ruff` | dev | `>=0.17.6` | 0.17.6 | CLI в `Makefile` |

## Импортируются, но не объявлены в `pyproject.toml`

Нет.
