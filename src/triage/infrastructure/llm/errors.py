"""Ошибки LLM-адаптера: `LLMConfigError` — чужая настройка SDK, `LLMUnavailableError` — провайдер не ответил,
`LLMContractError` — ответ нарушает контракт."""

from triage.domain.errors import ModelError


class LLMConfigError(Exception):
    """Окружение меняет запрос SDK в обход `Settings`: адаптер не собирается."""


class LLMUnavailableError(ModelError):
    """Провайдер не ответил (`openai.APIError`): сеть, таймаут, HTTP-статус (после ретраев SDK, где они положены), обрыв или событие ошибки в стриме; без тела ответа."""


class LLMContractError(ModelError):
    """Ответ провайдера нарушает контракт: отказ модели, `finish_reason` `length` / `content_filter`, кадр стрима не декодируется или чужой формы, ответ не по схеме и после validation retry, векторы чужой формы или с чужими номерами, негодный ход агента (нет `finish_reason`, нет ни вызовов, ни текста, аргументы вызова не разобрать, они не объект или содержат `NaN` либо бесконечность); без текста ответа."""
