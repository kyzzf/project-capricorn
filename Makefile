.PHONY: install install-all run web text overlay test check

install:
	uv sync

install-all:
	uv sync --extra overlay --extra edge --extra dev

run:
	uv run main.py

web:
	uv run main.py --mode web

text:
	uv run main.py --mode text

overlay:
	uv run --extra overlay main.py --overlay

test:
	uv run --extra dev pytest -v

check:
	uv run main.py --check
