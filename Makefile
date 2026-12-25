.PHONY: install test demo lint clean

install:
	uv sync --extra dev

test:
	uv run python -m pytest

demo:
	uv run xie-eval run -c scenarios/act_agent/suites/act_agent_otel.yaml --output-dir demo-output

clean:
	rm -rf .pytest_cache demo-output runs comparisons logs
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
