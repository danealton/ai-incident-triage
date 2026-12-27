"""`python -m build_index` подпроцессом: код выхода и вывод. Вне мутаций: код в подпроцессе не мутирован."""

import os
import subprocess
import sys
from pathlib import Path

from apps import TEST_API_KEYS

ROOT = Path(__file__).parent.parent


def test_refusal_is_exit_code_and_one_line(tmp_path: Path) -> None:
    # Рабочий каталог временный: настоящий `.env` не читается.
    environment = {name: value for name, value in os.environ.items() if not name.startswith(("TRIAGE_", "OPENAI_"))}
    environment |= {"PYTHONPATH": str(ROOT / "scripts"), "TRIAGE_API_KEYS": TEST_API_KEYS}

    result = subprocess.run(
        [sys.executable, "-m", "build_index"], cwd=tmp_path, env=environment, capture_output=True, text=True, check=False
    )

    assert (result.returncode, result.stdout, result.stderr) == (1, "", "make index: TRIAGE_KNOWLEDGE_DIR is not set\n")
