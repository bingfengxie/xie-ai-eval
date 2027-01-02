.PHONY: install test lint run init-db reset-db clean

install:
	uv sync --extra dev

test:
	uv run python -m pytest

lint:
	uv run ruff check src tests

init-db:
	uv run python -c "from com.ai.eval.core.db import init_database; print('database ready:', init_database())"

reset-db:
	@echo "WARNING: dropping and recreating all tables (data will be lost)"
	uv run python -c "from com.ai.eval.core.db import init_database; init_database(rebuild=True); print('database rebuilt')"

run:
	uv run uvicorn com.ai.eval.web.app:app --host 127.0.0.1 --port 8000

clean:
	rm -rf .pytest_cache .ruff_cache demo-output runs comparisons logs
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -name .DS_Store -delete
