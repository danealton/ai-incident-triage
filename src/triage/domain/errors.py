"""Доменные ошибки жизненного цикла инцидента."""


class InvalidTransitionError(Exception):
    """Переход запрещён из текущего статуса; инцидент остаётся как был."""


class IncidentNotFoundError(Exception):
    """Инцидента с таким id нет."""
