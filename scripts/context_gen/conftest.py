import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

RepoFactory = Callable[[dict[str, str]], Path]


@pytest.fixture
def make_repo() -> Iterator[RepoFactory]:
    # Не tmp_path: его нумерованные каталоги общие для параллельных форков
    # mutmut, и с ним мутанты случайно получали статус suspicious.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)

        def make(files: dict[str, str]) -> Path:
            for relative, text in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            return root

        yield make
