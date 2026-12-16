# AI Incident & Bug Triage

Сквозной проект курса **Edge of Tomorrow** (трек 1 — SaaS Backend), недели 1–5.
Ментор — [@larchanka](https://github.com/larchanka). Ревью идёт по спецификациям, код не показываем.

Сервис принимает багрепорты/алерты, сопоставляет их с логами, документацией
и кодовой базой и предлагает первичное решение, теги и ответственного инженера.
На неделе 1 — каркас: HTTP API, структуры данных, in-memory хранилище,
правиловые эвристики триажа. LLM и RAG подключаются на неделях 3–4.

## Дорожная карта

- **Неделя 1 (Done):** HTTP API каркас, базовые модели, in-memory store, эвристический триаж, `make check`
- **Неделя 2:** TDD и устойчивое ядро: статусы жизненного цикла инцидента, сохранение результата триажа, изоляция стора через DI; хранилище in-memory, БД (SQLite/SQLModel) отложена — DI позволит заменить стор без правок эндпоинтов
- **Неделя 3:** Интеграция LLM: структурированный вывод (JSON mode / Tool calling), промпт-инжиниринг триажа, fallback на эвристики
- **Неделя 4:** RAG и инструменты: поиск по истории похожих инцидентов и документации, MCP-интеграция (GitHub/Slack/Jira)
- **Неделя 5:** Evals & Benchmarks: датасет инцидентов, метрики точности триажа (Precision/Recall назначения), нагрузочные смоук-тесты

## Требования

- Python 3.15+, [uv](https://docs.astral.sh/uv/)
- `make`

## Быстрый старт

```bash
make install            # зависимости + .venv, git-хуки из .githooks/
cp .env.example .env    # конфиг
make check              # быстрый гейт перед коммитом: ruff, mypy, pytest с покрытием, context/
make check-full         # + мутации (mutmut, cosmic-ray) — перед пушем в PR, его же гоняет CI
make dev                # uvicorn --factory --reload на :8000, настройки из .env
```

## API

Эндпоинты, DTO и жизненный цикл инцидента — в [спеке ядра](docs/specs/01-core-module.md).

Пример:

```bash
curl -X POST localhost:8000/incidents \
  -H 'content-type: application/json' \
  -d '{"title": "Login fails", "description": "401 on token refresh"}'
```

## Харнесс и процесс

- Coding-агент: **Claude Code** + `rtk` (см. `AGENTS.md`)
- Работа — **только через Pull Request**, прямых пушей в `main` нет
- Проверочные команды: `make check` перед коммитом, `make check-full` перед PR; CI (GitHub Actions) гоняет `make check-full` на каждый PR и пуш в `main`
