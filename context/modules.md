# Каталог модулей

<!-- Сгенерировано scripts/context_gen — не править руками, обновлять через `make docs` -->

| Модуль | Назначение | Импортирует | Используется в | Тесты |
| :--- | :--- | :--- | :--- | :--- |
| [`triage`](../src/triage/__init__.py) | Пакет сервиса триажа; `main()` — запуск uvicorn (CLI `triage`). | — | — | — |
| [`triage.application`](../src/triage/application/__init__.py) | Приложение: сценарии работы с инцидентами поверх доменных портов. | — | — | — |
| [`triage.application.service`](../src/triage/application/service.py) | Сценарии инцидентов: создание с триажем, чтение, закрытие. | `triage.domain`, `triage.domain.errors`, `triage.domain.lifecycle`, `triage.domain.models`, `triage.domain.ports` | `triage.main` | `conftest.py`, `test_api.py`, `test_body_limit.py`, `test_service.py` |
| [`triage.domain`](../src/triage/domain/__init__.py) | Домен: сущности, правила жизненного цикла и порты — без фреймворков и инфраструктуры. | — | `triage.application.service` | `test_lifecycle.py` |
| [`triage.domain.errors`](../src/triage/domain/errors.py) | Доменные ошибки: жизненный цикл инцидента и отказ триажёра. | — | `triage.application.service`, `triage.domain.lifecycle`, `triage.main` | `fakes.py`, `test_lifecycle.py`, `test_service.py` |
| [`triage.domain.lifecycle`](../src/triage/domain/lifecycle.py) | Правила жизненного цикла инцидента: new → triaging → triaged → resolved. | `triage.domain.errors`, `triage.domain.models` | `triage.application.service` | `test_lifecycle.py` |
| [`triage.domain.models`](../src/triage/domain/models.py) | Доменные сущности и DTO (pydantic): инцидент, вход, результат триажа. | — | `triage.application.service`, `triage.domain.lifecycle`, `triage.domain.owners`, `triage.domain.ports`, `triage.infrastructure.heuristic`, `triage.infrastructure.memory`, `triage.main` | `fakes.py`, `test_api.py`, `test_heuristic.py`, `test_lifecycle.py`, `test_models.py`, `test_owners.py`, `test_properties.py`, `test_service.py` |
| [`triage.domain.owners`](../src/triage/domain/owners.py) | Реестр владельцев: категория инцидента → дежурная команда. | `triage.domain.models` | `triage.infrastructure.heuristic` | `test_owners.py` |
| [`triage.domain.ports`](../src/triage/domain/ports.py) | Порты домена: триажёр (AI-порт) и репозиторий инцидентов. | `triage.domain.models` | `triage.application.service` | `test_service.py` |
| [`triage.infrastructure`](../src/triage/infrastructure/__init__.py) | Инфраструктура: адаптеры доменных портов и настройки окружения. | — | — | — |
| [`triage.infrastructure.config`](../src/triage/infrastructure/config.py) | Настройки сервиса из окружения и `.env` (префикс `TRIAGE_`). | — | `triage.main` | `apps.py`, `conftest.py`, `test_api.py`, `test_api_contract.py`, `test_api_fuzz.py`, `test_app.py`, `test_body_limit.py`, `test_config.py`, `test_properties.py`, `test_validation.py` |
| [`triage.infrastructure.heuristic`](../src/triage/infrastructure/heuristic.py) | Адаптер триажёра на эвристиках: категория по ключевым словам, владелец из реестра. | `triage.domain.models`, `triage.domain.owners` | `triage.main` | `conftest.py`, `test_heuristic.py` |
| [`triage.infrastructure.memory`](../src/triage/infrastructure/memory.py) | In-memory адаптер репозитория инцидентов: данные живут до рестарта процесса. | `triage.domain.models` | `triage.main` | `conftest.py`, `test_service.py` |
| [`triage.main`](../src/triage/main.py) | Точка входа: FastAPI-приложение, эндпоинты инцидентов и сборка зависимостей. | `triage.application.service`, `triage.domain.errors`, `triage.domain.models`, `triage.infrastructure.config`, `triage.infrastructure.heuristic`, `triage.infrastructure.memory` | — | `apps.py`, `conftest.py`, `test_api.py`, `test_api_contract.py`, `test_api_fuzz.py`, `test_app.py`, `test_body_limit.py`, `test_properties.py`, `test_validation.py` |
