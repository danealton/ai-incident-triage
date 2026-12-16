"""Доменные ошибки: жизненный цикл инцидента и отказ триажёра."""


class InvalidTransitionError(Exception):
    """Переход запрещён из текущего статуса; инцидент остаётся как был."""


class IncidentNotFoundError(Exception):
    """Инцидента с таким id нет."""


class TriageMismatchError(Exception):
    """Результат триажа относится к другому инциденту (LLM05); инцидент остаётся как был."""


class TriagerError(Exception):
    """Триажёр не дал результата (модель недоступна, ответ нарушил контракт); база для fallback."""
