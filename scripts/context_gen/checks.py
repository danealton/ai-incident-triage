"""Проверки документов агента, которые не генерируются: ссылки, пути, наличие."""

import re
from pathlib import Path

HAND_WRITTEN = ("context/architecture.md", "context/conventions.md")
# Сгенерированные документы не проверяем: их ссылки ведут на ручные
# документы (наличие проверяет missing_hand_written) и на исходники,
# из которых они и построены.
CHECKED_DOCS = ("AGENTS.md", *HAND_WRITTEN)
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
REPO_PATH = re.compile(r"`((?:src|tests|scripts|docs|context)/[^`\s:]+)`")
EXTERNAL_LINK = re.compile(r"[a-z]+:")


def missing_hand_written(root: Path) -> list[str]:
    return [
        f"{path}: ручной документ отсутствует"
        for path in HAND_WRITTEN
        if not (root / path).exists()
    ]


def dead_references(root: Path) -> list[str]:
    problems = []
    for doc in (root / path for path in CHECKED_DOCS):
        if not doc.exists():
            continue
        name = doc.relative_to(root).as_posix()
        text = doc.read_text()
        for target in MARKDOWN_LINK.findall(text):
            path = target.split("#")[0]
            is_local = path and not EXTERNAL_LINK.match(path)
            if is_local and not (doc.parent / path).exists():
                problems.append(f"{name}: битая ссылка → {target}")
        problems += [
            f"{name}: нет пути `{path}`"
            for path in REPO_PATH.findall(text)
            if not (root / path).exists()
        ]
    return problems
