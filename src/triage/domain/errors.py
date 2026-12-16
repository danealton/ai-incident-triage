"""Доменные ошибки жизненного цикла инцидента."""


class InvalidTransitionError(Exception):
    """Переход запрещён из текущего статуса; инцидент остаётся как был."""


class IncidentNotFoundError(Exception):
    """Инцидента с таким id нет."""


class TriageMismatchError(Exception):
    """Результат триажа относится к другому инциденту (LLM05); инцидент остаётся как был."""
