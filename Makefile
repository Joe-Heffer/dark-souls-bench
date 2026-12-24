.PHONY: install lint format typecheck test cov smoke build docs docs-serve check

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

docs:
	uv run --group docs mkdocs build --strict

docs-serve:
	uv run --group docs mkdocs serve

check: lint typecheck cov
