VENV ?= .venv
PY   := $(VENV)/bin/python
PIP  := $(VENV)/bin/pip

# Pick a Python whose `ensurepip` actually works. Homebrew's 3.14 currently
# ships a broken ensurepip on macOS, so fall back to 3.13/3.12 if present.
PYTHON ?= $(shell command -v python3.13 || command -v python3.12 || command -v python3.11 || command -v python3)

.PHONY: install test test-rust test-all demo demo-walkthrough platform-up clean

$(VENV)/bin/activate:
	@echo "Using interpreter: $(PYTHON)"
	$(PYTHON) -m venv $(VENV)
	$(PIP) install -q --upgrade pip
	$(PIP) install -q -e ".[dev]"

install: $(VENV)/bin/activate

test: install
	$(PY) -m pytest -q

test-rust:
	cd auth-service && cargo test --quiet

test-all: test test-rust

demo: install
	$(PY) -m osb.main

# A scripted curl walkthrough against a running `make demo` server.
demo-walkthrough:
	@bash scripts/walkthrough.sh

# Boot all three services together. Each runs in the foreground in its own
# subshell — Ctrl-C kills them all.
platform-up: install
	@bash scripts/platform-up.sh

clean:
	rm -rf $(VENV) .pytest_cache **/__pycache__ src/*.egg-info auth-service/target
