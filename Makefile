.PHONY: install install-all run web text overlay test check

install:
	uv sync

install-all:
	uv sync --extra edge --extra dev

run:
	uv run main.py --mode desktop

web:
	uv run main.py --mode web

text:
	uv run main.py --mode text

overlay:
	uv run main.py --mode desktop

test:
	uv run --extra dev pytest -v

check:
	uv run main.py --check
