# Конвенции

Пишется вручную. `make check` проверяет только ссылки и пути.

## Код

- Python 3.15, `mypy --strict`, `ruff`; новых зависимостей без обсуждения не добавлять.
- Модели — pydantic v2; ограничения входа — через `Field(...)`, а не ручные проверки.
- У каждого модуля `src/triage` — docstring в одну строку о его назначении:
  из неё генерируется [modules.md](modules.md).
- Комментарии и docstring — на русском, идентификаторы — на английском.

## Ошибки

- HTTP-ошибки поднимаются только в `src/triage/main.py` через `HTTPException`.
- Невалидный вход отдаёт pydantic/FastAPI (`422`), руками не дублируем.

## Тесты

- `tests/`, pytest; HTTP — через `fastapi.testclient.TestClient`.
- Запуск: `make test`; полная проверка перед коммитом — `make check`.
- Тесты тулинга лежат рядом с его кодом (`scripts/context_gen/`, файлы `test_*.py`);
  `scripts/` в `pythonpath`, `testpaths` и путях ruff/mypy.

## Документация агента

- `context/index.md`, `modules.md`, `signatures.md`, `dependencies.md` —
  генерируются `make docs`, руками не правятся.
- После изменений в `src/` или `tests/` — `make docs`; `make docs-check` (часть
  `make check`) падает, если сгенерированное устарело, ручного документа нет или
  в `AGENTS.md` и ручных документах битые ссылки и пути.
