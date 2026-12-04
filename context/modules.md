# Каталог модулей

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

| Модуль | Назначение | Импортирует | Используется в | Тесты |
| :--- | :--- | :--- | :--- | :--- |
| [`triage`](../src/triage/__init__.py) | Пакет сервиса триажа; `main()` — запуск uvicorn (CLI `triage`). | — | — | — |
| [`triage.config`](../src/triage/config.py) | Настройки сервиса из окружения и `.env` (префикс `TRIAGE_`). | — | `triage.main` | — |
| [`triage.main`](../src/triage/main.py) | HTTP-слой: FastAPI-приложение и эндпоинты инцидентов. | `triage.config`, `triage.models`, `triage.service`, `triage.store` | — | `conftest.py`, `test_api.py`, `test_properties.py`, `test_validation.py` |
| [`triage.models`](../src/triage/models.py) | Доменные сущности и DTO (pydantic): инцидент, вход, результат триажа. | — | `triage.main`, `triage.service`, `triage.store` | `test_api.py`, `test_properties.py`, `test_service.py`, `test_store.py` |
| [`triage.service`](../src/triage/service.py) | Триаж инцидента эвристическими правилами: теги, ответственный, предлагаемое исправление. | `triage.models` | `triage.main` | `test_service.py` |
| [`triage.store`](../src/triage/store.py) | In-memory хранилище инцидентов и правила их жизненного цикла. | `triage.models` | `triage.main` | `conftest.py`, `test_api.py`, `test_store.py` |
