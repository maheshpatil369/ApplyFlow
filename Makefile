.PHONY: install dev test lint typecheck css build check run migrate backup zip clean

install:
	pip install -r requirements-dev.txt

run:
	uvicorn app.main:app --reload

migrate:
	python -m app.cli init-db

test:
	pytest

lint:
	ruff check . && ruff format --check .

typecheck:
	mypy app

css:
	cd frontend && npm install && npm run build:css

# "Production build": compile CSS (if Node is available), byte-compile, migrate a throwaway SQLite DB in /tmp
# (never the DATABASE_URL from .env), verify config.
build:
	@if command -v npm >/dev/null; then $(MAKE) css; else echo "npm not found: using committed app/static/css/app.css"; fi
	python -m compileall -q app
	SCRATCH=$$(mktemp -d) && APPLYFLOW_DATA_DIR=$$SCRATCH DATABASE_URL=sqlite:///$$SCRATCH/build.db python -m app.cli init-db
	python -m app.cli check-config

check: lint typecheck test build

backup:
	python -m app.cli backup

zip: clean
	cd .. && rm -f ApplyFlow.zip && zip -rq ApplyFlow.zip ApplyFlow -x 'ApplyFlow/.env' 'ApplyFlow/data/*' 'ApplyFlow/.venv/*' 'ApplyFlow/frontend/node_modules/*' '*/__pycache__/*' '*.pyc'

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
