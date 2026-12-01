"""CLI генератора: перегенерировать context/ или проверить, что он актуален."""

from pathlib import Path


def run(root: Path, check: bool) -> tuple[int, list[str]]:
    raise NotImplementedError
