.PHONY: install check lint typecheck test docs-check dev

install:
	uv sync

lint:
	uv run ruff check src tests

typecheck:
	uv run mypy src

test:
	uv run pytest

docs-check:
	uv run python scripts/gen_layout.py --check

check: lint typecheck test docs-check

dev:
	uv run uvicorn triage.main:app --reload
