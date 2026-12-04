# Бэклог: отложенные рекомендации ревью

Рекомендации ментора, которые осознанно не взяты в работу сразу. Перед
спекой новой недели — пройти список; взятый пункт удаляется отсюда в
том же PR, где он сделан.

| Что | Когда | Откуда |
| --- | --- | --- |
| Сбой триажа между `start_triage` и `complete_triage` (таймаут, 429, невалидный JSON от LLM) оставит инцидент в `triaging` без легального пути повторить триаж. Заложить в спеку: гарантированный fallback на эвристики внутри триажёра или переход отката (`fail_triage` / retry) | Спека недели 3 | [ревью PR #4](https://github.com/danealton/ai-incident-triage/pull/4), п. 2 |
| `scripts/context_gen/extract.py` видит только `ast.FunctionDef`: `async def` молча выпадет из `context/signatures.md`. Добавить `ast.AsyncFunctionDef` и префикс `async ` в сигнатуре | С первым `async def` в `src/` | [ревью PR #3](https://github.com/danealton/ai-incident-triage/pull/3), п. 1 |
| Профиль `gate` в `tests/conftest.py` — `derandomize=True`: гейт всегда гоняет одну и ту же выборку из 200 примеров. Иногда (локально или отдельным ручным/ночным прогоном) запускать Hypothesis со случайным seed (`--hypothesis-seed=...`) | При следующей правке PBT или CI | [ревью PR #5](https://github.com/danealton/ai-incident-triage/pull/5), рек. 1 |
| `_encodable` в `src/triage/main.py` при `UnicodeEncodeError` убирает только ключ `input`. Допущение верно для стандартных ошибок FastAPI/Pydantic; кастомный валидатор, кладущий входную строку в `msg` или `ctx`, снова даст 500 | С первым кастомным валидатором | [ревью PR #5](https://github.com/danealton/ai-incident-triage/pull/5), рек. 2 |
| `405` на неподдержанный метод отдаёт `Allow` только с методами первого совпавшего маршрута (`OPTIONS /incidents` → `Allow: POST`, хотя есть и `GET`) — поведение Starlette, нарушение RFC 9110. Проверка Schemathesis `allow_header_conformance` выключена в `tests/test_api_contract.py`; вернуть, когда починит фреймворк или появится клиент, которому нужен `Allow` | При обновлении FastAPI/Starlette | фаззинг Schemathesis, ДЗ №4 |
