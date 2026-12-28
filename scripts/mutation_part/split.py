"""Деление непроверенных мутантов базы cosmic-ray на равные части; запуск — make cosmic-ray."""

from pathlib import Path


def split(session: Path, index: int, total: int) -> None:
    """Удаляет из базы чужих непроверенных мутантов."""
    raise NotImplementedError
