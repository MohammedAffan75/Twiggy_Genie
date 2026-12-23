.PHONY: install run test lint typecheck migrate seed eval

install:
	uv sync --dev

run:
	uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

test:
	uv run pytest -q --cov=app --cov-report=term-missing

lint:
	uv run ruff check .

typecheck:
	uv run mypy app

migrate:
	uv run alembic upgrade head

seed:
	uv run python -m scripts.seed --if-empty

eval:
	uv run python -m evals.run_intents
