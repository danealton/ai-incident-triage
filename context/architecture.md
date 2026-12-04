# Архитектура

Пишется вручную. `make check` проверяет только ссылки и пути; при смене
слоёв или пути запроса — обновить этот файл. Факты о символах и импортах —
в сгенерированных [modules.md](modules.md) и [dependencies.md](dependencies.md).

## Обзор

Монолит на FastAPI из трёх слоёв, всё в одном процессе:

```mermaid
graph TD
    Client["Клиент"] --> HTTP["HTTP: triage.main"]
    HTTP --> Service["Триаж: triage.service"]
    HTTP --> Store["Хранилище: triage.store"]
    Service --> Models["Модели: triage.models"]
    Store --> Models
```

| Слой | Модуль | Ответственность |
| --- | --- | --- |
| HTTP | `src/triage/main.py` | маршруты, коды ответов (`404`, `409`, `422` от pydantic через свой обработчик), DI стора |
| Домен | `src/triage/service.py`, `src/triage/models.py` | правила триажа; сущности и DTO с валидацией |
| Хранение | `src/triage/store.py` | in-memory словарь инцидентов; правила жизненного цикла |

Конфиг — `src/triage/config.py` (`TRIAGE_*` из окружения и `.env`).

Контракт ядра — [спека](../docs/specs/01-core-module.md).

## Стор и DI

Эндпоинты получают стор через `Depends(get_store)`; `get_store` отдаёт
единственный стор процесса. Тесты подменяют его через
`app.dependency_overrides` — у каждого теста свежий `IncidentStore`.

## Жизненный цикл

`new → triaging → triaged → resolved`; `resolved` — терминальный.
Переходы — только методами стора (`start_triage`, `save_triage`,
`resolve`), общего `set_status` нет. Недопустимый переход →
`InvalidTransitionError`, статус не меняется; эндпоинт `resolve`
переводит её в `409`. Переход по неизвестному `id` →
`IncidentNotFoundError`, эндпоинт `resolve` отдаёт `404`. Инцидент в сторе не мутируется — переход
заменяет его копией.

## Путь запроса `POST /incidents`

1. FastAPI валидирует тело как `IncidentIn`; ошибка → `422`.
2. `store.add` присваивает `id`, `created_at` (UTC) и статус `new`.
3. `store.start_triage` → `triaging`.
4. `triage(incident)` подбирает теги и ответственного по ключевым словам.
5. `store.save_triage` → `triaged` и сохраняет `TriageResult` на инциденте.
6. Ответ — `201 Incident`.

## Ограничения текущего состояния

- Стор in-memory: данные живут до рестарта процесса, один процесс uvicorn.
- Триаж синхронный внутри запроса, `triaging` снаружи не наблюдаем.
