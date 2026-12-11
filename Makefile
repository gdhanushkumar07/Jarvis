export DYLD_FALLBACK_LIBRARY_PATH := /opt/homebrew/lib:$(DYLD_FALLBACK_LIBRARY_PATH)
UV ?= uv
BIN := .venv/bin
.PHONY: setup run test lint migrate backup doctor install-service uninstall-service

setup:
	$(UV) sync --locked
	$(BIN)/jarvis init

run:
	$(BIN)/uvicorn jarvis.main:app --host 127.0.0.1 --port 8000

test:
	$(BIN)/pytest -q

lint:
	$(BIN)/ruff check jarvis scripts tests
	$(BIN)/mypy jarvis

migrate backup doctor:
	$(BIN)/jarvis $@

install-service uninstall-service:
	$(BIN)/python scripts/service.py $@
