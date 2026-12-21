# Спека: ядро триажа (core module)

Статус: реализовано, в `main`.
Источники: ДЗ №2 (`homework/week-1/02-assignment.md` в репо курса),
задел из ревью ДЗ №1 (@larchanka): DI для стора, персистентность
`TriageResult`, статусы жизненного цикла.

Спека фиксирует контракт **до кода** (SDD): реализация и тесты обязаны
ей соответствовать, расхождение = баг реализации.

## Назначение

Приём инцидента по HTTP, валидация входа, сохранение в хранилище,
синхронный триаж эвристиками, выдача статуса жизненного цикла.

## DTO / контракты

- **`IncidentIn`** (вход): `title` (1..200 симв.), `description`
  (1..10 000 симв.), `source` (до 100 симв., default `"manual"`), `severity` (`low|medium|high|critical`,
  default `medium`). Нарушение → `422` с телом `{"detail": [...]}` как у
  FastAPI; у ошибки, чей `input` не кодируется в UTF-8 (одиночный
  суррогат), поля `input` нет. Тело запроса больше 128 KiB → `413` до
  разбора JSON (формат тела ответа — за фреймворком).
- **`TriageResult`**: `incident_id`, `tags[]`, `assignee` (str|null),
  `suggested_fix`, `confidence` (0..1). Заменён 2026-12-16: поля
  результата — раздел 1.1 [спеки 04](04-llm-api-integration.md).
- **`IncidentStatus`**: `new → triaging → triaged → resolved`;
  `resolved` — терминальное состояние.
- **`Incident`** (сущность и ответ API): поля `IncidentIn` +
  `id`, `status: IncidentStatus` (default `new`),
  `created_at` (UTC, ставится при приёме),
  `triage: TriageResult | null` (default `null`).

## API

| Метод | Путь | Ответ | Ошибки |
| --- | --- | --- | --- |
| GET | `/health` | `{"status": "ok"}` | — |
| POST | `/incidents` | `201 Incident` (`status=triaged`, `triage` заполнен) | `400` (тело не декодируется), `413`, `422` |
| GET | `/incidents` | `200 list[Incident]` | — |
| GET | `/incidents/{id}` | `200 Incident` | `404` |
| POST | `/incidents/{id}/resolve` | `200 Incident` (`status=resolved`) | `404`, `409` если уже `resolved` |

## Жизненный цикл

- `store.add` → `status=new`, `created_at=now(UTC)`.
- `store.start_triage`: `new` → `triaging`.
- `store.save_triage`: `triaging` → `triaged` + персистит `TriageResult` на инциденте.
  Инвариант: `status == triaged ⇒ triage != null` и
  `triage != null ⇒ status ∈ {triaged, resolved}` (resolve сохраняет
  результат триажа; resolve из `new`/`triaging` допустим и без него).
- `store.resolve`: любое не-`resolved` → `resolved`.
- Переход из недопустимого статуса → `InvalidTransitionError`, статус
  не меняется. Проверка — в сторе (единый источник правил жизненного
  цикла); эндпоинт `resolve` переводит ошибку в `409`.
- Переход по неизвестному `id` → `IncidentNotFoundError`; эндпоинт
  `resolve` переводит её в `404` — одним вызовом стора, без
  предварительного `get`.
- В рамках одного `POST /incidents` инцидент проходит
  `new → triaging → triaged` синхронно.

Публичные методы стора — **только легальные переходы**
(`add`, `list`, `get`, `start_triage`, `save_triage`, `resolve`);
общего `set_status` нет, нелегальный переход отклоняется стором.

## Шаги реализации

1. Модели: `IncidentStatus`, поля `status`/`created_at`/`triage` у `Incident`.
2. Стор: методы-переходы; DI-провайдер `get_store()` в `main.py`.
3. Эндпоинты: `Depends(get_store)`; `POST /incidents` возвращает `Incident`;
   новый `POST /incidents/{id}/resolve`.
4. Тесты: `dependency_overrides` для изоляции стора; позитив,
   граничный случай (`untriaged`; со спеки 04 — `other`), невалидный вход, `resolve` (`404`/`409`).

## Negative Constraints

- Без БД и миграций — только in-memory `IncidentStore`. SQLite/SQLModel
  из роадмапа отложен: ядру хватает in-memory, а DI позволяет заменить
  стор отдельным шагом без правок эндпоинтов.
- Без async/очередей — триаж синхронный внутри запроса.
- Без LLM и абстракции `BaseTriager` — задел недели 3 (YAGNI).
- Без новых зависимостей.
- Изменения только в `src/triage`, `tests`, `docs/specs`
  (+ перегенерация `context/` и правка `context/architecture.md`,
  `context/conventions.md`; в `README.md` таблица API
  заменяется ссылкой на эту спеку, строка недели 2 в роадмапе
  уточняется под in-memory).

## Допущения и ограничения

- Контракт `POST /incidents` (терминальный `status` в ответе) валиден,
  пока триаж выполняется внутри запроса — включая `await` LLM-вызова
  на неделе 3. Переход на очередь сменит контракт на
  `status=triaging` + поллинг `GET /incidents/{id}`.
- `triaging` внутри запроса пока не наблюдаем снаружи — задел под
  асинхронный триаж.
- In-memory: данные теряются при рестарте; один процесс uvicorn,
  без требований к конкурентности.
- `GET /incidents` без пагинации.

## Изменения после ревью

- 2026-12-03, ревью ДЗ №2: переход по неизвестному `id` бросает
  доменную `IncidentNotFoundError` вместо `KeyError`; `resolve` отдаёт
  `404` одним вызовом стора (без `get` перед переходом).
- 2026-12-04, ДЗ №3: ответ `422` без поля `input` у ошибки, чей вход не
  кодируется в UTF-8 — раньше такой запрос давал `500` (найдено
  property-based тестом).
- 2026-12-04, ДЗ №4: лимиты `description` (10 000) и `source` (100) —
  `422`; тело больше 128 KiB — `413` (guardrail LLM10, спека
  [03-architecture-security.md](03-architecture-security.md), раздел 4.1).
