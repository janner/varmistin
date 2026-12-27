PY ?= $(HOME)/.varmistin/venv/bin/python

.PHONY: install check lint test run claims converge generate cold-run env-build env-test

install:
	uv pip install --python $(PY) -e '.[dev]'

lint:
	$(PY) -m ruff check src tests

test:
	$(PY) -m pytest -q

check: lint test

env-build:
	$(PY) -m varmistin env build --repo .

env-test:
	$(PY) -m varmistin env test --repo .

run:
	PYTHON=$(PY) ./scripts/converge.sh clean

converge:
	PYTHON=$(PY) ./scripts/converge.sh clean charge reload

cold-run:
	PYTHON=$(PY) ./scripts/converge.sh --cold clean charge reload

generate:
	PYTHON=$(PY) ./scripts/generate-converge.sh

claims:
	$(PY) -m varmistin claims
