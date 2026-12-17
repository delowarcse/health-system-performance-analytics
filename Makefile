PY ?= .venv/bin/python
export PYTHONPATH := src

.PHONY: setup all generate build publish tableau deploy figures serve test lint clean

setup:            ## create the virtualenv and install
	python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev]"

all:              ## full pipeline: data -> warehouse -> analytics -> Tableau -> Snowflake scripts
	$(PY) -m hspa all

generate build publish tableau deploy figures:
	$(PY) -m hspa $@

serve:            ## dashboard at http://localhost:8000
	cd site && ../$(PY) -m http.server 8000

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check src tests

clean:
	rm -rf data/warehouse.duckdb target tableau/extracts/ed_star.hyper
