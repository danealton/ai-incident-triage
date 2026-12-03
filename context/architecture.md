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
| HTTP | `src/triage/main.py` | маршруты, коды ответов (`404`, `422` от pydantic) |
| Домен | `src/triage/service.py`, `src/triage/models.py` | правила триажа; сущности и DTO с валидацией |
| Хранение | `src/triage/store.py` | in-memory словарь инцидентов |

Конфиг — `src/triage/config.py` (`TRIAGE_*` из окружения и `.env`).

## Путь запроса `POST /incidents`

1. FastAPI валидирует тело как `IncidentIn`; ошибка → `422`.
2. `store.add` присваивает `id` и сохраняет `Incident`.
3. `triage(incident)` подбирает теги и ответственного по ключевым словам.
4. Ответ — `TriageResult`; сам результат триажа не сохраняется.

## Ограничения текущего состояния

- Стор — глобальный объект модуля `main`, состояние общее для всех тестов.
- Данные живут до рестарта процесса.
