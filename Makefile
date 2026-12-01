.PHONY: install check lint typecheck test docs docs-check dev

install:
	uv sync

lint:
	uv run ruff check src tests scripts

typecheck:
	uv run mypy src scripts

test:
	uv run pytest

docs:
	PYTHONPATH=scripts uv run python -m context_gen

docs-check:
	PYTHONPATH=scripts uv run python -m context_gen --check

check: lint typecheck test docs-check

dev:
	uv run uvicorn triage.main:app --reload
