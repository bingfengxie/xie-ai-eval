.PHONY: install test demo lint clean

install:
	uv sync --extra dev

test:
	uv run python -m pytest

demo:
	uv run xie-eval demo --workdir demo-output

clean:
	rm -rf .pytest_cache demo-output .xie-eval runs comparisons
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
