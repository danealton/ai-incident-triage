.PHONY: install check check-push check-full lint typecheck boundaries test cov mutants mutmut cosmic-ray audit secrets nightly docs docs-check dev api-key index

install:
	uv sync
	git config core.hooksPath .githooks

lint:
	uv run ruff check src tests scripts

# tests — чтобы fake-адаптеры сверялись с портами домена.
typecheck:
	uv run mypy src scripts tests

# Границы слоёв: контракты import-linter в pyproject.toml.
boundaries:
	uv run lint-imports

test:
	uv run pytest

cov:
	uv run coverage run -m pytest
	uv run coverage report

# Все мутации. Вызовы по порядку, а не зависимости: с make -j cosmic-ray менял бы src/, пока его копирует mutmut.
# Часть задана явно: make mutants PARTS=8 передал бы её дальше и проверил бы только долю.
mutants:
	$(MAKE) mutmut
	$(MAKE) cosmic-ray PART=0 PARTS=1

# Кэш mutants/ удаляется: у mutmut нет полного перезапуска, а выжившие из кэша
# могут не перепроверяться. mutmut results печатает только неубитых мутантов.
mutmut:
	rm -rf mutants scripts/mutants
	uv run mutmut run
	@survivors=$$(uv run mutmut results) && test -z "$$survivors" || { echo "$$survivors"; exit 1; }
	cd scripts && uv run mutmut run
	@survivors=$$(cd scripts && uv run mutmut results) && test -z "$$survivors" || { echo "$$survivors"; exit 1; }

# В CI мутанты разделены: PART — номер части с нуля, PARTS — их число. Без ?=: переменная окружения урезала бы гейт молча.
PART = 0
PARTS = 1
cosmic-ray:
	rm -rf mutants
	mkdir -p mutants
	@# test-command ищет байткод в mutants/pycache, но сам не пишет: без этого шага библиотеки компилирует каждый мутант.
	@# Только .venv: .pyc из src/ устарел бы вместе с мутантом.
	PYTHONPYCACHEPREFIX=mutants/pycache uv run python -m compileall -q -j 0 .venv
	@# cosmic-ray пишет мутантов прямо в src/: контрольные суммы ловят невосстановленный файл.
	@# Сверка — в trap той же строки, что и exec: срабатывает и при его падении, и при Ctrl+C.
	@find src -name '*.py' -exec shasum {} + > mutants/src.sha
	uv run cosmic-ray init cosmic-ray.toml mutants/cosmic-ray.sqlite
	uv run cr-filter-pragma mutants/cosmic-ray.sqlite
	@# После фильтра: пропуски по pragma иначе перекосили бы части.
	@PYTHONPATH=scripts uv run python -m mutation_part mutants/cosmic-ray.sqlite $(PART) $(PARTS)
	@# Набор, красный и без мутанта, «убил» бы всех: прогон без мутанта — до и после.
	uv run cosmic-ray baseline cosmic-ray.toml
	trap 'shasum -c --quiet mutants/src.sha || { echo "cosmic-ray не восстановил src/: git diff src/" >&2; exit 1; }' EXIT; \
	trap 'exit 130' INT TERM; \
	uv run cosmic-ray exec cosmic-ray.toml mutants/cosmic-ray.sqlite
	uv run cosmic-ray baseline cosmic-ray.toml
	@# Не cr-report и не cr-rate: они считают убитым всё, что не выжило, — и непроверенное тоже.
	@PYTHONPATH=scripts uv run python -m mutation_gate mutants/cosmic-ray.sqlite \
		|| { uv run cr-report --surviving-only --show-diff mutants/cosmic-ray.sqlite; \
		echo "cosmic-ray: проверены не все мутанты или есть выжившие — список выше" >&2; exit 1; }

# Уязвимости зависимостей из uv.lock (с хешами); ходит в сеть — не на коммит.
audit:
	uv export --locked --format requirements-txt --no-emit-project --quiet -o .audit-requirements.txt
	ignore=$$(PYTHONPATH=scripts uv run python -m audit_ignore .pip-audit-ignore) && \
	uv run pip-audit -r .audit-requirements.txt --disable-pip --require-hashes $$ignore; \
	status=$$?; rm -f .audit-requirements.txt; exit $$status

# Секреты во всей истории git (gitleaks — системный, brew install gitleaks).
secrets:
	gitleaks git --redact --no-banner

# Ночной прогон: свежие CVE для неизменного uv.lock и Hypothesis со случайным seed.
# Тесты идут и после упавшего аудита, как в CI: одна поломка не скрывает другую.
nightly:
	$(MAKE) audit; audit=$$?; \
	uv run pytest --hypothesis-profile=nightly; tests=$$?; \
	exit $$((audit | tests))

docs:
	PYTHONPATH=scripts uv run python -m context_gen

docs-check:
	PYTHONPATH=scripts uv run python -m context_gen --check

# Быстрый гейт — перед каждым коммитом.
check: lint typecheck boundaries cov docs-check

# Перед пушем (хук pre-push) и в CI: на PR и на main.
check-push: check audit secrets

# Полный гейт, с мутациями; локально — по желанию. CI на каждый PR гоняет то же отдельными заданиями.
check-full: check-push mutants

dev:
	uv run uvicorn --factory triage.main:app_from_env --reload

# Новый ключ клиента: make api-key TENANT=acme. Имя идёт через окружение, а не текстом рецепта: shell его не
# разбирает (`$` раскрывает сам make).
TENANT ?= dev
api-key: export TENANT := $(TENANT)
api-key:
	@PYTHONPATH=scripts uv run python -m api_key "$$TENANT"

# Индексы базы знаний: корпус knowledge/ → TRIAGE_KNOWLEDGE_DIR. Нужны .env и сервер эмбеддингов.
index:
	@PYTHONPATH=scripts uv run python -m build_index
