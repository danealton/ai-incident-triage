import sys
from pathlib import Path

import gen_layout
import pytest


def test_public_symbols_filters_private_and_lowercase(tmp_path: Path) -> None:
    mod = tmp_path / "mod.py"
    mod.write_text(
        "CONST = 1\n"
        "value = 2\n"
        "OTHER: int = 3\n"
        "def public():\n    pass\n"
        "def _private():\n    pass\n"
        "class Public:\n    pass\n"
        "class _Hidden:\n    pass\n"
    )
    assert gen_layout.public_symbols(mod) == ["CONST", "OTHER", "public", "Public"]


def test_module_summary_truncates_long_symbol_lists(tmp_path: Path) -> None:
    mod = tmp_path / "mod.py"
    mod.write_text("".join(f"def f{i}():\n    pass\n" for i in range(gen_layout.MAX_SYMBOLS + 1)))
    assert gen_layout.module_summary(mod).endswith("…")


def test_main_rewrites_block_and_check_detects_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pkg = tmp_path / "src" / "triage"
    pkg.mkdir(parents=True)
    (pkg / "a.py").write_text("def ok():\n    pass\n")
    agents = tmp_path / "AGENTS.md"
    agents.write_text(f"intro\n{gen_layout.START}\nstale\n{gen_layout.END}\n")
    monkeypatch.setattr(gen_layout, "ROOT", tmp_path)
    monkeypatch.setattr(gen_layout, "AGENTS", agents)

    monkeypatch.setattr(sys, "argv", ["gen_layout.py"])
    assert gen_layout.main() == 0
    assert "a.py" in agents.read_text()

    monkeypatch.setattr(sys, "argv", ["gen_layout.py", "--check"])
    assert gen_layout.main() == 0

    (pkg / "b.py").write_text("def other():\n    pass\n")
    assert gen_layout.main() == 1
