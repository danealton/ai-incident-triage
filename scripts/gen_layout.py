"""Regenerate the Layout block in AGENTS.md from the source tree.

Usage:
  python3 scripts/gen_layout.py          # rewrite the block in place
  python3 scripts/gen_layout.py --check  # exit 1 if the block is stale, 2 if markers are missing
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "AGENTS.md"
DIRS = ["src/triage", "tests"]
START = "<!-- layout:start -->"
END = "<!-- layout:end -->"
MAX_SYMBOLS = 6
NAME_WIDTH = 14


def public_symbols(path: Path) -> list[str]:
    tree = ast.parse(path.read_text())
    names = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not node.name.startswith("_"):
                names.append(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id.isupper():
                    names.append(t.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id.isupper():
                names.append(node.target.id)
    return names


def module_summary(path: Path) -> str:
    symbols = public_symbols(path)
    if len(symbols) > MAX_SYMBOLS:
        symbols = symbols[:MAX_SYMBOLS] + ["…"]
    return ", ".join(symbols)


def render() -> str:
    lines = ["```text"]
    for dirname in DIRS:
        base = ROOT / dirname
        files = sorted(base.glob("*.py"))
        if not files:
            continue
        lines.append(f"{dirname}/")
        for i, f in enumerate(files):
            branch = "└──" if i == len(files) - 1 else "├──"
            lines.append(f"  {branch} {f.name:<{NAME_WIDTH}} # {module_summary(f)}")
    lines.append("```")
    return "\n".join(lines)


def main() -> int:
    block = f"{START}\n{render()}\n{END}"
    text = AGENTS.read_text()
    if START not in text or END not in text:
        print("layout markers not found in AGENTS.md", file=sys.stderr)
        return 2
    head, _, rest = text.partition(START)
    _, _, tail = rest.partition(END)
    updated = head + block + tail
    if "--check" in sys.argv:
        if updated == text:
            print("AGENTS.md layout is up to date")
            return 0
        print("AGENTS.md layout is stale — run: python3 scripts/gen_layout.py", file=sys.stderr)
        return 1
    AGENTS.write_text(updated)
    print("AGENTS.md layout regenerated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
