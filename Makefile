PYTHON_INTERP ?= python3.11

ifeq ($(OS),Windows_NT)
  PY := $(if $(wildcard .venv/Scripts/python.exe),.venv/Scripts/python.exe,python)
else
  PY := $(if $(wildcard .venv/bin/python),.venv/bin/python,python)
endif

.PHONY: setup_venv deps deps_prod lint test typecheck deploy_manual

setup_venv:
	$(PYTHON_INTERP) -m venv .venv

deps:
	$(PY) -m pip install -r requirements-dev.txt

deps_prod:
	$(PY) -m pip install -r requirements.txt

lint:
	$(PY) -m ruff check .

test:
	PYTHONPATH=. $(PY) -m pytest --cov=src --cov-report=term-missing --verbose

typecheck:
	$(PY) -m mypy src

deploy_manual:
	gcloud builds submit . \
	  --project=your-project-id \
	  --config=cloudbuild.yaml \
	  --substitutions=SHORT_SHA=$$(git rev-parse --short HEAD),COMMIT_SHA=$$(git rev-parse HEAD)
