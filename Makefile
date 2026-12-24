.PHONY: install lint format typecheck test cov smoke build docs docs-preview docs-serve check

install:
	uv sync --extra claude --extra dashboard
	uv run pre-commit install

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

test:
	uv run pytest -q

cov:
	uv run pytest --cov

smoke:
	uv run dsbench run --agent scripted --attempts 1 --out ci-results
	uv run dsbench report ci-results

build:
	uv build

# The website, with the finished runs in RESULTS. Preview with `make docs-preview`.
RESULTS ?= results
docs:
	uv run --group docs dsbench site $(RESULTS) -o build/results-site
	uv run --group docs mkdocs build --strict
	cp -r build/results-site/dashboard site/results/dashboard

docs-preview: docs
	uv run python -m http.server --directory site --bind 127.0.0.1 8000

docs-serve:
	uv run --group docs mkdocs serve

check: lint typecheck cov
