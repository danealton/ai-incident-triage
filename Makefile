.PHONY: install check lint typecheck test cov mutants docs docs-check dev

install:
	uv sync

lint:
	uv run ruff check src tests scripts

typecheck:
	uv run mypy src scripts

test:
	uv run pytest

cov:
	uv run coverage run -m pytest
	uv run coverage report

# Кэш mutants/ удаляется: у mutmut нет полного перезапуска, а выжившие из кэша
# могут не перепроверяться. mutmut results печатает только неубитых мутантов.
mutants:
	rm -rf mutants scripts/mutants
	uv run mutmut run
	@survivors=$$(uv run mutmut results); test -z "$$survivors" || { echo "$$survivors"; exit 1; }
	cd scripts && uv run mutmut run
	@survivors=$$(cd scripts && uv run mutmut results); test -z "$$survivors" || { echo "$$survivors"; exit 1; }

docs:
	PYTHONPATH=scripts uv run python -m context_gen

docs-check:
	PYTHONPATH=scripts uv run python -m context_gen --check

check: lint typecheck cov docs-check mutants

dev:
	uv run uvicorn triage.main:app --reload
